"""Song folder -> minus/plus videos (+ the printable score PDF): the whole pipeline.

  load + validate (song.json, timing.json, score)  ->  engrave (cached)  ->  chords for the header
  ->  plus audio (from the folder, or synthesized + mixed)  ->  frames + ffmpeg
"""
import json
import os
import shutil
import time
from pathlib import Path

from . import chords, engrave, musescore, render, score, styles, synth
from . import song as songmod


class Context:
    """Everything prepared for rendering one song."""


def log_to(path):
    lines = []

    def log(msg):
        print(msg, flush=True)
        lines.append(msg)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    return log


def chord_events(song, xml, eng_dir, log):
    """Header chords: the score's chord symbols spelled as MuseScore engraved them (its own reading,
    saved by the layout pass), then song.json overrides. Returns [{bar, beat, name}]."""
    src = score.harmonies(xml)
    by_bar = {}
    for h in src:
        by_bar.setdefault(h["bar"], []).append(h)
    ms = chords.mscz_harmonies(Path(eng_dir) / "layout/mscz/score.mscz")
    events, guessed = [], []
    for bar in range(1, song.timing.n + 1):
        hs = by_bar.get(bar, [])
        mh = ms[bar - 1] if bar - 1 < len(ms) else []
        # MuseScore's reading wins; it may drop a root (kind "none" with a text prints just the text)
        ok = len(hs) == len(mh) and all(
            m[0] is None or (h["root"] is not None and m[0] == chords.to_tpc(*h["root"])) for h, m in zip(hs, mh))
        for j, h in enumerate(hs):
            if ok:
                r, name, b = mh[j]
                text = chords.display(r, name, b, song.spelling)
            else:
                text = chords.fallback_display(h, song.spelling)
            events.append({"bar": bar, "beat": h["beat"], "name": text, "kind": h["kind"]})
        if hs and not ok:
            guessed.append(bar)
    if guessed:
        log(f"WARNING: MuseScore's reading of the chord symbols in bars {guessed[:10]} doesn't line up with the "
            f"score; the header shows a best guess there - compare with the engraving")
    score_names = {}
    for e in events:
        score_names.setdefault(e["bar"], []).append((float(e["beat"]), e["name"]))
    for bar, items in sorted(song.overrides.items()):
        if not 1 <= bar <= song.timing.n:
            log(f"WARNING: song.json chords: bar {bar} is outside 1..{song.timing.n}")
            continue
        new = [(b, chords.display(*chords.parse_symbol(s), song.spelling)) for b, s in items if s is not None]
        if bar in score_names and score_names[bar] != new:
            log(f"note: bar {bar}: song.json chord {new or '(none)'} replaces the score's {score_names[bar]} "
                f"in the header only (the engraving shows the score's)")
        events = [e for e in events if e["bar"] != bar] + [{"bar": bar, "beat": b, "name": n} for b, n in new]
    return events


def symbol_display(song):
    def f(sym):
        return chords.display(*chords.parse_symbol(sym), song.spelling)
    return f


def prepare(song_dir, work=None, log=print, pdf_out=None):
    ctx = Context()
    song = songmod.load(song_dir)
    work = Path(work) if work else song.dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    ctx.song, ctx.work = song, work
    for w in song.warnings:
        log("WARNING: " + w)
    spath = score.find_score(song.dir, song.score_name)
    log(f"song: {song.title} ({song.artist}) - {song.instrument}; {song.timing.n} bars; score {spath.name}; "
        f"format {song.format}")
    # an .mscz is exported once, with the printable PDF in the same launch (drafts and full renders
    # share it); a .musicxml needs no launch here
    xml, pdf = score.acquire(spath, work, pdf_style=styles.print_style(song.spelling), pdf_out=pdf_out)
    clean, notes = score.clean(xml)
    if notes:
        log("score cleaned for the video: " + "; ".join(notes))
    errors, warnings = score.validate(clean, song.timing.n, song.timing.meter)
    for w in warnings:
        log("WARNING: " + w)
    if errors:
        raise SystemExit("The score can't be rendered:\n  - " + "\n  - ".join(errors))
    ctx.clean = clean
    v = song.video
    t0 = time.time()
    ctx.eng = engrave.engrave(clean, work, view_w=v["view_width_px"], space_px=v["staff_space_px"],
                              band_sp=v["band_spaces"], tight_gap=v["line_gap_spaces"], spelling=song.spelling, log=log)
    if musescore.LAUNCHES:
        log(f"engraving done in {time.time() - t0:.0f} s: {musescore.summary()}")
    events = chord_events(song, clean, ctx.eng, log)
    ctx.track = chords.ChordTrack(events, song.timing)
    ctx.renderer = render.Renderer(song, ctx.track, ctx.eng, chord_names=symbol_display(song))
    (work / "chords.json").write_text(json.dumps([{"bar": e["bar"], "beat": float(e["beat"]) + 1, "name": e["name"],
                                                   "t": round(e["t"], 3)} for e in ctx.track.events],
                                                 indent=0, ensure_ascii=False))
    return ctx


def plus_audio(ctx, log):
    """The plus track: the song folder's, else synthesized from the score and mixed (cached by inputs)."""
    song = ctx.song
    if song.plus:
        return song.plus
    key = score.sha(json.dumps({"v": synth.SYNTH_VERSION, "score": score.sha(ctx.clean, 64), "bars": song.timing.bars,
                                "minus": [song.minus.name, song.minus.stat().st_size], "cfg": song.plus_cfg},
                               sort_keys=True))
    d = ctx.work / "plus" / key
    out = d / "plus.wav"
    if (d / "done").exists():
        log(f"plus audio: cached {out}")
        return out
    d.mkdir(parents=True, exist_ok=True)
    src = d / "score.musicxml"
    src.write_text(ctx.clean, encoding="utf-8")
    ev = score.events(src)
    (d / "events.json").write_text(json.dumps(ev, indent=0))
    n = synth.render_part(ev, song.timing, d / "part.wav", song.plus_cfg)
    peak, gain = synth.mix_plus(song.minus, d / "part.wav", out, song.plus_cfg["part_db"])
    (d / "done").write_text("ok\n")
    log(f"plus audio: {n} notes synthesized (GM program {song.plus_cfg['program']}), mixed at "
        f"{song.plus_cfg['part_db']:+g} dB, peak {peak:+.1f} dB -> gain {gain:+.1f} dB")
    return out


def span(song, bars):
    """(start, end, fade) of a render: the whole song, or a draft of bars A-B (from 0 s when A = 1 so
    the count-in shows; else 1 s before bar A)."""
    if not bars:
        return 0.0, song.end, song.timing.fade_out
    a, b = bars
    if not 1 <= a <= b <= song.timing.n:
        raise SystemExit(f"--bars {a}-{b}: the song has bars 1-{song.timing.n}")
    start = 0.0 if a == 1 else max(song.timing.bar(a)["t0"] - 1.0, 0.0)
    end = min(song.timing.bar(b)["t1"] + 0.5, song.end)
    return start, end, 0.7


def make_pdf(song, work, target):
    """The printable score (print style, with its title, tempo and section marks) at target. An .mscz/.mscx
    was printed in its export launch (score.acquire copied it there); a MusicXML score gets its own
    launch, cached by the score file's bytes + the style."""
    spath = score.find_score(song.dir, song.score_name)
    if spath.suffix.lower() in (".mscz", ".mscx"):
        if not Path(target).exists():
            raise SystemExit(f"the PDF of {spath.name} was not exported")
        return
    style_text = styles.print_style(song.spelling)
    d = Path(work) / "pdf" / score.sha(spath.read_bytes() + style_text.encode())
    if not (d / "done").exists():
        d.mkdir(parents=True, exist_ok=True)
        (d / "print.mss").write_text(style_text)
        musescore.run_job(d, [{"in": spath.resolve(), "out": [d / "score.pdf"]}], style=d / "print.mss", name="pdf")
        (d / "done").write_text("ok\n")
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(d / "score.pdf", target)


def run(song_dir, bars=None, only=None, still=None, work=None, out=None):
    song = songmod.load(song_dir)
    out = Path(out) if out else song.dir / "video"
    work = Path(work) if work else song.dir / "work"
    log = log_to(work / "render.log")
    log(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} render {song_dir} bars={bars} only={only} still={still}")
    name = f"{song.slug}_{song.instrument}"
    full = bars is None and still is None
    pdf_target = out / f"{name}.pdf" if full else None
    ctx = prepare(song_dir, work, log, pdf_out=pdf_target)
    if still is not None:
        t, png = still
        ctx.renderer.still(t, png)
        log(f"still {t:.2f} s -> {png}")
        return
    if pdf_target:
        make_pdf(song, work, pdf_target)
        log(f"score PDF -> {pdf_target}")
    start, end, fade = span(song, bars)
    suffix = "" if full else f"_draft_bars{bars[0]}-{bars[1]}"
    for kind in ("minus", "plus"):
        if only and kind != only:
            continue
        audio = song.minus if kind == "minus" else plus_audio(ctx, log)
        target = out / f"{name}_{kind}{suffix}.mp4"
        side = target.with_suffix(".timing.json")
        # the new video and its timing are made beside the old pair and replace it only when both are complete;
        # a failed render keeps the previous video with its own timing
        tmp_mp4 = target.with_name(target.stem + ".part.mp4")
        tmp_side = side.with_name(side.stem + ".part.json")
        t0 = time.time()
        try:
            n = ctx.renderer.encode(audio, tmp_mp4, start, end, fade, log=log)
            write_video_timing(song, tmp_side, start)
            os.replace(tmp_mp4, target)
            try:
                os.replace(tmp_side, side)
            except OSError:
                side.unlink(missing_ok=True)  # never leave the old timing beside the new video
                raise
        finally:
            tmp_mp4.unlink(missing_ok=True)
            tmp_side.unlink(missing_ok=True)
        log(f"{kind}: {n} frames ({start:.2f}-{end:.2f} s) -> {target} in {time.time() - t0:.0f} s")
    log(musescore.summary())


def write_video_timing(song, side, start):
    """Beside each finished video: its bars on the video's own clock (clip start subtracted) and the
    offset between video and score bar numbers (amt.json of the song folder, if any)."""
    import json
    tj = json.loads((song.dir / "timing.json").read_text(encoding="utf-8"))
    aj = song.dir / "amt.json"
    off = json.loads(aj.read_text(encoding="utf-8")).get("bar_offset", 0) if aj.exists() else 0
    bars = [dict(n=b["n"], t0=round(b["t0"] - start, 4), t1=round(b["t1"] - start, 4),
                 beats=[round(x - start, 4) for x in b.get("beats", [])]) for b in tj["bars"]]
    side.write_text(json.dumps({"clip_start": start, "bar_offset": off, "bars": bars}, indent=0), encoding="utf-8")
