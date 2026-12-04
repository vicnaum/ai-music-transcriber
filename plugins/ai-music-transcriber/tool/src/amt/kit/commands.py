"""amt tool TOOL SONG ...: ready-made tools for the AI transcriber (and for anyone checking a score).

All positions are bar/beat on the song's own beat grid (song.json); bar 0 = the pickup measure.

  grid-check SONG                    is the beat grid right? backing onsets vs the grid, per 8-bar block
  offsets SONG                       where melody onsets sit vs the beat / 8th / 16th / triplet grids
  view SONG A [B]                    per bar: pitch runs (CREPE), onset peaks, loudness per 16th
  bars SONG A [B]                    per bar: the detected notes (beat pitch len vel kind)
  choruses SONG --period 32 --first 5 [--count 3]   the same tune-bar of every chorus side by side
  cqt SONG A B OUT.png [--score X]   spectrogram with grid + detected notes (+ a score's notes)
  cqt-all SONG OUTDIR [--per 4] [--score X]   the same for the whole song, A..B per image
  pitch-energy SONG A B NOTE...      dB of given pitches per 8th in the part vs the backing
  fine-spec SONG BAR BEAT0 BEAT1 NOTE...   long-FFT levels (harmonics 1-3) of notes in a short window
  midi-dump SONG FILE.mid [A B]      any MIDI (e.g. the backing transcription) as bar:beat NOTE(len)
  ref-dump FILE.mxl [--transpose N] [--part I]   a reference score per measure: beat:pitch/dur
  figure-fit SONG BARS BEAT0 BEAT1   compare instances of a figure: onset means/spread, 8th vs triplet fit
  skeleton SONG OUT.ly               LilyPond skeleton: pickup, every bar with | % bar N, sections, breaks
  check SONG SCORE.ly [--worst 25]   compile -> match vs detected notes -> chroma vs the part ->
                                     silent downbeats -> worst bars (+ overlay images, audio renders)
  render SONG SCORE.(ly|mid) OUTPREFIX    score alone / with the backing / A-B (original left) mp3s
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

from .core import Song, compile_ly, ly_key, midi_of, nm, score_notes


# --- grid / timing -------------------------------------------------------------------------------
def grid_check(a):
    import librosa
    s = Song(a.song)
    y = s.load("backing")
    sr, hop = 22050, 128
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    times = librosa.frames_to_time(np.arange(len(env)), sr=sr, hop_length=hop)
    at = lambda ts: env[np.clip(np.searchsorted(times, ts), 0, len(env) - 1)]
    g = s.grid
    nb = g.bar_start_beat(s.bars) + s.meter
    beats = np.arange(g.bar_start_beat(1), nb)
    print("onset strength at the grid, by global shift (higher = better):")
    for sh in range(-60, 61, 10):
        vals = [at(np.array([g.time_of(b + q / 4) for b in beats]) + sh / 1000).mean() for q in range(4)]
        print(f"  shift {sh:+4d} ms: beat {vals[0]:.3f}  e {vals[1]:.3f}  & {vals[2]:.3f}  a {vals[3]:.3f}")
    print("best shift per 8-bar block (constant = a lag, changing = drift / wrong tempo):")
    for b0 in range(1, s.bars + 1, 8):
        b1 = min(b0 + 7, s.bars)
        bb = np.arange(g.bar_start_beat(b0), g.bar_start_beat(b1) + s.meter)
        ts = np.array([g.time_of(b) for b in bb])
        best = max(((at(ts + sh / 1000).mean(), sh) for sh in range(-80, 81, 5)))
        print(f"  bars {b0:3d}-{b1:3d}: {best[1]:+3d} ms (strength {best[0]:.2f})")


def offsets(a):
    s = Song(a.song)
    mel = [n for n in s.notes if n["kind"] == "mel"]
    pos = np.array([s.grid.beat_of(n["s"]) for n in mel])
    dur = np.array([s.grid.beat_of(n["e"]) - s.grid.beat_of(n["s"]) for n in mel])
    for q, name in [(1.0, "beat"), (0.5, "8th"), (0.25, "16th"), (1 / 3, "8th-triplet")]:
        off = pos - np.round(pos / q) * q
        print(f"{name:12s}: mean {off.mean():+.3f}  median {np.median(off):+.3f}  mean|off| {np.abs(off).mean():.3f} beat")
    sel = dur >= 0.9
    off8 = pos - np.round(pos / 0.5) * 0.5
    if sel.any():
        print(f"long notes (>= 0.9 beat) vs the 8th grid: n={sel.sum()} mean {off8[sel].mean():+.3f} median {np.median(off8[sel]):+.3f}"
              "  (positive = played late / laid back)")
        hist, edges = np.histogram(off8[sel], bins=np.arange(-0.25, 0.26, 0.05))
        for h, e in zip(hist, edges):
            print(f"  {e:+.2f}..{e + 0.05:+.2f}: {'#' * int(h)}")
    off3 = pos - np.round(pos * 3) / 3
    eighth_like = np.abs(off8) <= np.abs(off3) + 1e-9
    print(f"onsets closer to the straight 8th grid than to the triplet grid: {eighth_like.mean():.0%}")


def _track(s: Song):
    """pYIN-free view data from the cached analysis: CREPE f0 + stem loudness + onset envelope."""
    import librosa
    cache = s.work / "kit_track.npz"
    crepe = s.work / "crepe_f0.npz"
    if cache.exists() and crepe.exists():
        d = np.load(cache)
        return {k: d[k] for k in d.files}
    y = s.load("stem", sr=22050)
    hop = 220
    env = librosa.onset.onset_strength(y=y, sr=22050, hop_length=hop)
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=hop)[0]
    tt = np.arange(len(env)) * hop / 22050
    if not crepe.exists():  # before `amt draft`: onsets and loudness only (enough to check the grid)
        print("(no pitch yet: `amt draft` has not run; showing onsets and loudness only)")
        return dict(t=tt, f0=np.full(len(tt), np.nan), conf=np.zeros(len(tt)), te=tt, env=env, rms=rms[:len(tt)])
    z = np.load(crepe)
    d = dict(t=z["t"], f0=z["crepe_f0"], conf=z["crepe_conf"], te=tt, env=env, rms=rms[:len(tt)])
    s.work.mkdir(parents=True, exist_ok=True)
    np.savez(cache, **d)
    return d


def view(a):
    from scipy.signal import find_peaks
    s = Song(a.song)
    d = _track(s)
    t, f0, conf = d["t"], d["f0"], d["conf"]
    midi = np.where(np.isfinite(f0) & (conf > 0.5), 69 + 12 * np.log2(np.nan_to_num(f0, nan=440) / 440), np.nan)
    te, env, rms = d["te"], d["env"], d["rms"]
    pk, _ = find_peaks(env, height=np.percentile(env, 80), distance=5)
    rdb = 20 * np.log10(rms + 1e-9)
    ref = np.percentile(rdb, 95)
    b0, b1 = s.bars_range(a.first, a.last or a.first)
    for bar in range(b0, b1 + 1):
        nb = s.pickup if bar == 0 else s.meter
        first = 1 if bar else s.meter - s.pickup + 1
        ts, tend = s.t(bar, first), s.t(bar, first + nb)
        bl = (tend - ts) / nb
        sel = np.where((t >= ts) & (t < tend))[0]
        segs, cur = [], None
        for i in sel:
            m = midi[i]
            if not np.isfinite(m):
                if cur:
                    segs.append(cur)
                cur = None
                continue
            r = int(round(m))
            if cur and cur[0] == r:
                cur[2] = i
            else:
                if cur:
                    segs.append(cur)
                cur = [r, i, i]
        if cur:
            segs.append(cur)
        out = [f"{nm(r)}@{(t[i0] - ts) / bl + first:.2f}/{(t[i1] - t[i0]) / bl:.2f}" for r, i0, i1 in segs if i1 - i0 >= 2]
        ons = [f"{(te[p] - ts) / bl + first:.2f}({env[p]:.0f})" for p in pk if ts <= te[p] < tend]
        lv = []
        for q in range(nb * 4):
            m = (te >= ts + q * bl / 4) & (te < ts + (q + 1) * bl / 4)
            lv.append(int(np.mean(rdb[m]) - ref) if m.any() else 0)
        print(f"bar {bar}")
        print("  pitch: " + " ".join(out))
        print("  onset: " + " ".join(ons))
        print("  dB/16: " + " ".join(f"{v:+d}" for v in lv))


def bars(a):
    s = Song(a.song)
    b0, b1 = s.bars_range(a.first, a.last or a.first)
    rows = {}
    for n in s.notes:
        bar, beat = s.bar_beat(n["s"])
        ln = s.grid.beat_of(n["e"]) - s.grid.beat_of(n["s"])
        rows.setdefault(bar, []).append(f"{beat:.2f} {nm(n['p'])} {ln:.2f} {n['vel']} {n['kind']}{n['flag']}")
    for bar in range(b0, b1 + 1):
        print(f"bar {bar}: " + (" · ".join(rows.get(bar, [])) or "(silence)"))


def choruses(a):
    s = Song(a.song)
    rows = {}
    for n in s.notes:
        bar, beat = s.bar_beat(n["s"])
        k = {"mel": "", "grace": "g", "harm": "h"}[n["kind"]]
        ln = s.grid.beat_of(n["e"]) - s.grid.beat_of(n["s"])
        rows.setdefault(bar, []).append(f"{k}{nm(n['p'])}@{beat:.2f}/{ln:.2f}{n['flag']}")
    count = a.count or max(1, (s.bars - a.first + 1) // a.period)
    for k in range(a.period):
        print(f"--- tune bar {k + 1}")
        for c in range(count):
            b = a.first + k + c * a.period
            if b <= s.bars:
                print(f"  b{b:3d}: " + " ".join(rows.get(b, ["-"])))


# --- spectrogram images --------------------------------------------------------------------------
def _cqt_image(s: Song, b0, b1, out, score=None, dpi=80):
    import librosa
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ts = s.t(b0, 1 if b0 else s.meter - s.pickup + 1) - 0.3
    te = s.t(b1 + 1, 1) + 0.3 if b1 < s.bars else s.t(b1, s.meter + 1) + 0.3
    sr, hop = 22050, 128
    y = s.load("stem", sr=sr, t0=ts, t1=te)
    mel = [n["p"] for n in s.notes if n["kind"] != "grace"]
    lo = int(np.percentile(mel, 1)) - 5 if mel else 52
    fmin = librosa.midi_to_hz(lo)
    nbins = 12 * 4 * 3
    C = np.abs(librosa.cqt(y, sr=sr, hop_length=hop, fmin=fmin, n_bins=nbins, bins_per_octave=36))
    D = librosa.amplitude_to_db(C, ref=np.max)
    times = max(0, ts) + np.arange(D.shape[1]) * hop / sr
    fig, ax = plt.subplots(figsize=(max(10, (b1 - b0 + 1) * 3.2), 7))
    ax.imshow(D, origin="lower", aspect="auto", cmap="magma", vmin=-60, vmax=0,
              extent=[times[0], times[-1], lo - 1 / 6, lo + nbins / 3 - 1 / 6])
    for bar in range(b0, b1 + 2):
        nb = s.pickup if bar == 0 else s.meter
        first = 1 if bar else s.meter - s.pickup + 1
        for k in range(nb * 2):
            x = s.t(bar, first + k / 2)
            if not ts <= x <= te:
                continue
            if k == 0:
                ax.axvline(x, color="white", lw=1.2, alpha=0.8)
                ax.text(x + 0.02, lo + nbins / 3 - 2, str(bar), color="white", fontsize=10)
            elif k % 2 == 0:
                ax.axvline(x, color="gray", lw=0.5, alpha=0.8)
            else:
                ax.axvline(x, color="gray", lw=0.3, ls=":", alpha=0.7)
    for n in s.notes:
        if n["e"] < ts or n["s"] > te:
            continue
        col = {"mel": "cyan", "grace": "lime", "harm": "yellow"}[n["kind"]]
        ax.add_patch(plt.Rectangle((n["s"], n["p"] - 0.45), n["e"] - n["s"], 0.9, fill=False, ec=col, lw=1))
    if score is not None:
        for s0, e0, p, _ in score:
            if e0 < ts or s0 > te:
                continue
            ax.add_patch(plt.Rectangle((s0, p - 0.3), e0 - s0, 0.6, fill=True, fc="white", alpha=0.35, ec="white"))
    ax.set_ylim(lo, lo + nbins / 3 - 1)
    yt = list(range(lo, lo + nbins // 3))
    ax.set_yticks(yt)
    ax.set_yticklabels([nm(m) for m in yt], fontsize=6)
    ax.set_xlim(ts, te)
    ax.set_title("cyan = detected melody, lime = grace, yellow = 2nd voice" + (", white = score" if score else ""), fontsize=9)
    plt.tight_layout()
    plt.savefig(out, dpi=dpi)
    plt.close(fig)
    return out


def cqt(a):
    s = Song(a.song)
    sc = score_notes(s, a.score) if a.score else None
    print(_cqt_image(s, int(a.first), int(a.last), a.out, sc))


def cqt_all(a):
    s = Song(a.song)
    sc = score_notes(s, a.score) if a.score else None
    od = Path(a.outdir)
    od.mkdir(parents=True, exist_ok=True)
    b = s.first_bar
    while b <= s.bars:
        e = min(b + a.per - 1, s.bars)
        print(_cqt_image(s, b, e, od / f"bars_{b:03d}-{e:03d}.png", sc))
        b = e + 1


def pitch_energy(a):
    import librosa
    s = Song(a.song)
    b0, b1 = int(a.first), int(a.last)
    ts = s.t(b0, 1)
    te = s.t(b1, s.meter + 1)
    sr, hop = 22050, 256
    fmin = librosa.note_to_hz("C2")
    res = {}
    for lab, which in (("part", "stem"), ("back", "backing")):
        y = s.load(which, sr=sr, t0=ts, t1=te)
        C = np.abs(librosa.cqt(y, sr=sr, hop_length=hop, fmin=fmin, n_bins=84, bins_per_octave=12))
        res[lab] = librosa.amplitude_to_db(C, ref=1.0)
    times = ts + np.arange(res["part"].shape[1]) * hop / sr
    for name in a.notes:
        k = midi_of(name) - 36
        print(f"== {name}  (dB per 8th; part = the separated part, back = the backing)")
        for lab in ("part", "back"):
            for bar in range(b0, b1 + 1):
                row = []
                for e in range(s.meter * 2):
                    x0, x1 = s.t(bar, 1 + e / 2), s.t(bar, 1.5 + e / 2)
                    m = (times >= x0) & (times < x1)
                    row.append(int(res[lab][k, m].mean()) if m.any() else -99)
                print(f"  {lab} bar {bar:3d}: " + " ".join(f"{v:4d}" for v in row))


def fine_spec(a):
    import librosa
    s = Song(a.song)
    ts, te = s.t(int(a.bar), float(a.beat0)), s.t(int(a.bar), float(a.beat1))
    sr = 44100
    y = s.load("stem", sr=sr, t0=ts, t1=te)
    n = max(len(y), 16384)
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y)), n=n))
    freqs = np.fft.rfftfreq(n, 1 / sr)
    db = 20 * np.log10(spec / spec.max() + 1e-12)
    print(f"bar {a.bar} beats {a.beat0}-{a.beat1} ({te - ts:.3f} s), levels relative to the strongest peak:")
    for name in a.notes:
        f = librosa.note_to_hz(name)
        out = []
        for h in (1, 2, 3):
            m = (freqs > f * h * 2 ** (-0.4 / 12)) & (freqs < f * h * 2 ** (0.4 / 12))
            out.append(f"h{h}:{db[m].max():6.1f}dB")
        print(f"  {name:4s} ({f:7.1f} Hz): " + "  ".join(out))


def midi_dump(a):
    import pretty_midi
    s = Song(a.song)
    pm = pretty_midi.PrettyMIDI(a.file)
    b0, b1 = s.bars_range(a.first, a.last)
    for inst in pm.instruments:
        print(f"=== {inst.name or 'track'} program={inst.program} drum={inst.is_drum} notes={len(inst.notes)}")
        rows = {}
        for n in sorted(inst.notes, key=lambda n: n.start):
            bar, beat = s.bar_beat(n.start)
            if b0 <= bar <= b1:
                ln = s.grid.beat_of(n.end) - s.grid.beat_of(n.start)
                rows.setdefault(bar, []).append(f"{beat:.2f}{nm(n.pitch)}({ln:.2f})")
        for bar in sorted(rows):
            print(f"  {bar:3d}: " + " ".join(rows[bar]))


def ref_dump(a):
    from music21 import converter, interval
    sc = converter.parse(a.file)
    if a.transpose:
        sc = sc.transpose(interval.Interval(a.transpose))
    part = sc.parts[a.part]
    ks = sc.analyze("key")
    ts = sc.flatten().getElementsByClass("TimeSignature")
    print(f"### {Path(a.file).name}: key ~ {ks}, time {ts[0].ratioString if ts else '?'}, "
          f"{len(part.getElementsByClass('Measure'))} measures, part {a.part} of {len(sc.parts)}"
          + (f", transposed {a.transpose:+d}" if a.transpose else ""))
    from music21 import harmony
    for m in part.getElementsByClass("Measure"):
        items = []
        chords = [c.figure for c in m.recurse().getElementsByClass(harmony.ChordSymbol)]
        for n in m.recurse().notesAndRests:
            if isinstance(n, harmony.ChordSymbol):
                continue
            off = float(n.getOffsetInHierarchy(m))
            tup = "t" if n.duration.tuplets else ""
            nmx = "r" if n.isRest else ("<" + " ".join(p.nameWithOctave for p in n.pitches) + ">" if n.isChord else n.pitch.nameWithOctave)
            g = "g" if n.duration.isGrace else ""
            tie = "~" if (not n.isRest and n.tie is not None and n.tie.type in ("start", "continue")) else ""
            items.append(f"{g}{off + 1:.2f}:{nmx}/{float(n.quarterLength):.2f}{tup}{tie}")
        print(f"m{m.number:3d}: " + (f"[{' '.join(chords)}] " if chords else "") + " ".join(items))


def figure_fit(a):
    """Instances of one figure (the same beats in several bars): where does each onset really sit?"""
    s = Song(a.song)
    bars_ = [int(x) for x in a.bars.split(",")]
    lo, hi = float(a.beat0), float(a.beat1)
    inst = []
    for bar in bars_:
        on = sorted(s.bar_beat(n["s"])[1] for n in s.notes if n["kind"] == "mel" and s.bar_beat(n["s"])[0] == bar
                    and lo - 0.15 <= s.bar_beat(n["s"])[1] < hi)
        inst.append(on)
        print(f"  bar {bar:3d}: " + " ".join(f"{x:.2f}" for x in on))
    k = min((len(x) for x in inst if x), default=0)
    if not k:
        print("no melody onsets in that window")
        return
    common = [x for x in inst if len(x) == k]
    arr = np.array(common)
    mean, sd = arr.mean(axis=0), arr.std(axis=0)
    print(f"{len(common)} instances with {k} onsets: mean " + " ".join(f"{m:.2f}±{d:.2f}" for m, d in zip(mean, sd)))
    for name, q in (("straight 8ths", 0.5), ("16ths", 0.25), ("8th triplets", 1 / 3)):
        snap = np.round(mean / q) * q
        err = float(((arr - snap) ** 2).mean())
        print(f"  {name:13s}: reading {' '.join(f'{x:.2f}' for x in snap)}  mean squared error {err:.4f}")


# --- LilyPond skeleton -----------------------------------------------------------------------------
def skeleton(a):
    s = Song(a.song)
    cfg = s.cfg
    sections = {int(k): v for k, v in cfg.get("sections", {}).items()}
    bpm = cfg["grid"].get("bpm") or round(60 / s.beat_len())
    whole = {2: "R2", 3: "R2.", 4: "R1", 5: "R4*5", 6: "R1."}.get(s.meter, f"R4*{s.meter}")
    lines = [r'\version "2.24.0"', r'\header { tagline = ##f }', "",
             r"music = \fixed c' {", "  \\clef treble", f"  \\key {ly_key(cfg.get('key', 'c'))}", f"  \\time {s.meter}/4",
             f"  \\tempo 4 = {bpm:g}"]
    if s.pickup:
        lines += [f"  \\partial 4*{s.pickup}", f"  r4*{s.pickup} | % bar 0"]
    for bar in range(1, s.bars + 1):
        if bar in sections:
            lines += [f'  \\bar "||" \\sectionLabel "{sections[bar]}"', f"  \\barNumberCheck #{bar}"]
        lines.append(f"  {whole} | % bar {bar}")
    lines += ['  \\bar "|."', "}", "", "% layout only (delete to let LilyPond choose line breaks): 4 bars per line",
              "breaks = {"]
    if s.pickup:
        lines.append(f"  s4*{s.pickup}")
    lines += [f"  \\repeat unfold {max(1, s.bars // 4)} {{ s{'1' if s.meter == 4 else '4*' + str(s.meter)}*4 \\break }}", "}", "",
              r"\score {", r"  <<", r"    \new Staff \with { midiInstrument = " + f'"{a.instrument}"' + r" } \music",
              r"    \new Devnull \breaks", r"  >>", r"  \layout { indent = 0 }", r"  \midi { }", r"}", ""]
    Path(a.out).write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {a.out}: {'pickup + ' if s.pickup else ''}{s.bars} bars of {s.meter}/4, {len(sections)} section labels")


# --- check: compile -> compare -> chroma -> silent downbeats ----------------------------------------
def _match(s: Song, score, max_beats=0.75):
    det = [n for n in s.notes]
    pairs = []
    for i, d in enumerate(det):
        bd = s.grid.beat_of(d["s"])
        for j, (s0, e0, p, _) in enumerate(score):
            if p == d["p"]:
                dev = s.grid.beat_of(s0) - bd
                if abs(dev) <= max_beats:
                    pairs.append((abs(dev), i, j, dev))
    pairs.sort()
    ud, us, match = set(), set(), {}
    for _, i, j, dev in pairs:
        if i in ud or j in us:
            continue
        ud.add(i)
        us.add(j)
        match[i] = (j, dev)
    return det, match, us


def render_score(s: Song, score_path, prefix):
    """fluidsynth render of the score on the song clock -> PREFIX_score.wav (+ mp3s with the backing)."""
    import soundfile as sf
    from .. import engines
    score_path = Path(score_path)
    mid = compile_ly(score_path) if score_path.suffix == ".ly" else score_path
    notes = score_notes(s, mid)
    # re-time the MIDI onto the song clock (the LilyPond MIDI runs at its own \tempo)
    import pretty_midi
    pm = pretty_midi.PrettyMIDI()
    prog = s.cfg.get("instrument", {}).get("gm_program", 21)
    inst = pretty_midi.Instrument(program=prog)
    for s0, e0, p, _ in notes:
        inst.notes.append(pretty_midi.Note(velocity=90, pitch=int(p), start=s0, end=max(e0, s0 + 0.05)))
    pm.instruments.append(inst)
    prefix = Path(prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    timed = prefix.with_name(prefix.name + "_songclock.mid")
    pm.write(str(timed))
    wav = prefix.with_name(prefix.name + "_score.wav")
    engines.fluidsynth_render(timed, wav, gain=0.8)
    part, sr = sf.read(s.stem, always_2d=True)
    sc, sr2 = sf.read(str(wav), always_2d=True)
    sc = sc.mean(axis=1)
    if sr2 != sr:
        import librosa
        sc = librosa.resample(sc, orig_sr=sr2, target_sr=sr)
    n = len(part)
    sc = np.pad(sc, (0, max(0, n - len(sc))))[:n]
    pm_rms = np.sqrt(np.mean(part.mean(axis=1) ** 2))
    sc *= pm_rms / (np.sqrt(np.mean(sc ** 2)) + 1e-9)
    outs = {}
    if s.backing:
        back, _ = sf.read(s.backing, always_2d=True)
        back = back.mean(axis=1)
        back = np.pad(back, (0, max(0, n - len(back))))[:n]
        mix = back + sc
        outs["with_backing"] = mix
    outs["score_only"] = sc
    outs["ab_original_left_score_right"] = np.stack([part.mean(axis=1), sc], axis=1)
    from ..s2s.audio import write_mp3
    for k, x in outs.items():
        write_mp3(x, sr, prefix.with_name(f"{prefix.name}_{k}.mp3"))
    return wav, [prefix.with_name(f"{prefix.name}_{k}.mp3") for k in outs]


def _chroma16(s: Song, path):
    import librosa
    sr, hop = 22050, 256
    y, _ = librosa.load(str(path), sr=sr, mono=True)
    C = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop, norm=None)
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    t = librosa.frames_to_time(np.arange(C.shape[1]), sr=sr, hop_length=hop)
    out, act, keys = [], [], []
    for bar in range(1, s.bars + 1):
        for k in range(s.meter * 4):
            a0, a1 = s.t(bar, 1 + k / 4), s.t(bar, 1 + (k + 1) / 4)
            m = (t >= a0) & (t < a1)
            out.append(C[:, m].mean(axis=1) if m.any() else np.zeros(12))
            act.append(rms[m[:len(rms)]].mean() if m[:len(rms)].any() else 0)
            keys.append(bar)
    return np.array(out), np.array(act), np.array(keys)


def check(a):
    s = Song(a.song)
    ly = Path(a.score)
    work = ly.parent / "check"
    work.mkdir(exist_ok=True)
    print(f"== compile {ly.name}")
    mid = compile_ly(ly) if ly.suffix == ".ly" else ly
    sc = score_notes(s, mid)
    # bar count sanity
    last_bar = max(s.bar_beat(x[0])[0] for x in sc) if sc else 0
    print(f"   {len(sc)} score notes, last note in bar {last_bar} (song has {s.bars} bars)")
    print("== notes vs the detected notes (same pitch, within 0.75 beat)")
    det, match, used = _match(s, sc)
    bad_bars = {}
    stats = {}
    for i, d in enumerate(det):
        bar, beat = s.bar_beat(d["s"])
        st = stats.setdefault(d["kind"], [0, 0, []])
        st[0] += 1
        if i in match:
            st[1] += 1
            st[2].append(abs(match[i][1]))
            if abs(match[i][1]) >= 0.3:
                bad_bars.setdefault(bar, []).append(f"{nm(d['p'])}@{beat:.2f}{match[i][1]:+.2f}")
        elif d["kind"] != "grace" and not d.get("flag"):
            bad_bars.setdefault(bar, []).append(f"MISS {nm(d['p'])}@{beat:.2f}")
    extra = {}
    for j, (s0, e0, p, _) in enumerate(sc):
        if j not in used:
            bar, beat = s.bar_beat(s0)
            extra.setdefault(bar, []).append(f"{nm(p)}@{beat:.2f}")
    for k, (n, m, devs) in stats.items():
        print(f"   {k:5s}: {n} detected, {m} matched, mean |dev| {np.mean(devs) if devs else 0:.3f} beat, "
              f"<0.15: {sum(1 for x in devs if x < 0.15)}, <0.30: {sum(1 for x in devs if x < 0.3)}")
    print(f"   score notes with no detected partner: {sum(len(v) for v in extra.values())}")
    print("== render (fluidsynth, GM program of the song) and chroma similarity per bar")
    wav, mp3s = render_score(s, mid, work / ly.stem)
    A, aa, keys = _chroma16(s, s.stem)
    B, ba, _ = _chroma16(s, wav)
    athr = np.percentile(aa[aa > 0], 30) if (aa > 0).any() else 0
    bthr = np.percentile(ba[ba > 0], 30) if (ba > 0).any() else 0

    def sim(x, y):
        nx, ny = np.linalg.norm(x), np.linalg.norm(y)
        return float(x @ y / (nx * ny)) if nx > 0 and ny > 0 else np.nan
    rows = []
    for bar in range(1, s.bars + 1):
        ks = np.where(keys == bar)[0]
        best, v0 = None, np.nan
        for sh in range(-2, 3):
            vals = [sim(A[k], B[k + sh]) for k in ks if 0 <= k + sh < len(B) and aa[k] > athr and ba[k + sh] > bthr]
            v = np.nanmean(vals) if vals else np.nan
            if sh == 0:
                v0 = v
            if not np.isnan(v) and (best is None or v > best[0]):
                best = (v, sh)
        act_a, act_b = int(sum(aa[k] > athr for k in ks)), int(sum(ba[k] > bthr for k in ks))
        rows.append((bar, v0, best, act_a, act_b))
    valid = [r for r in rows if not np.isnan(r[1])]
    print(f"   mean similarity {np.mean([r[1] for r in valid]):.3f}")
    print("== silent downbeats in the score where the part sounds")
    silent = []
    for bar in range(1, s.bars + 1):
        x0, x1 = s.t(bar, 1), s.t(bar, 1.5)
        if any(s0 < x1 - 0.02 and e0 > x0 + 0.02 for s0, e0, *_ in sc):
            continue
        rec = [d for d in det if d["kind"] != "grace" and d["s"] < x1 - 0.02 and d["e"] > x0 + 0.02]
        if rec:
            silent.append(bar)
            print(f"   bar {bar:3d}: score silent on beat 1, the part plays " +
                  ", ".join(f"{nm(d['p'])} {s.grid.beat_of(d['s']) - s.grid.beat_of(x0):+.2f}" for d in rec))
    if not silent:
        print("   none")
    score_bad = {}
    for bar, v0, best, act_a, act_b in rows:
        pts = 0.0
        if not np.isnan(v0):
            pts += max(0, 0.9 - v0) * 10
        if best and best[1] != 0 and best[0] - (v0 if not np.isnan(v0) else 0) > 0.08:
            pts += 1
        pts += 0.7 * len(bad_bars.get(bar, [])) + 0.5 * len(extra.get(bar, [])) + max(0, abs(act_a - act_b) - 5) / 6
        pts += 2 if bar in silent else 0
        score_bad[bar] = pts
    worst = sorted(score_bad, key=lambda b: -score_bad[b])[:a.worst]
    print(f"== worst {len(worst)} bars (look at these; images in {work.name}/)")
    for bar in sorted(worst):
        r = rows[bar - 1]
        sim_txt = f"sim {r[1]:.2f}" if not np.isnan(r[1]) else "sim -"
        shift = f" (best shift {r[2][1]:+d}/16)" if r[2] and r[2][1] else ""
        print(f"   bar {bar:3d}: {sim_txt}{shift}, active 16ths part/score {r[3]}/{r[4]}"
              + (f"; off/missing: {' '.join(bad_bars[bar])}" if bar in bad_bars else "")
              + (f"; extra: {' '.join(extra[bar])}" if bar in extra else ""))
    if not a.no_images:
        groups, cur = [], []
        for b in sorted(worst):
            if cur and b - cur[0] >= 3:
                groups.append(cur)
                cur = []
            cur.append(b)
        if cur:
            groups.append(cur)
        for g in groups:
            _cqt_image(s, g[0], max(g[-1], g[0] + 1) if g[0] < s.bars else g[0], work / f"worst_{g[0]:03d}.png", sc)
    print("== listen: " + ", ".join(m.name for m in mp3s))


def render(a):
    s = Song(a.song)
    _, mp3s = render_score(s, a.score, a.outprefix)
    for m in mp3s:
        print("wrote", m)


TOOLS = {
    "grid-check": (grid_check, lambda p: None),
    "offsets": (offsets, lambda p: None),
    "view": (view, lambda p: (p.add_argument("first", type=int), p.add_argument("last", type=int, nargs="?"))),
    "bars": (bars, lambda p: (p.add_argument("first", type=int, nargs="?"), p.add_argument("last", type=int, nargs="?"))),
    "choruses": (choruses, lambda p: (p.add_argument("--period", type=int, default=32), p.add_argument("--first", type=int, default=1),
                                      p.add_argument("--count", type=int, default=0))),
    "cqt": (cqt, lambda p: (p.add_argument("first", type=int), p.add_argument("last", type=int), p.add_argument("out"),
                            p.add_argument("--score"))),
    "cqt-all": (cqt_all, lambda p: (p.add_argument("outdir"), p.add_argument("--per", type=int, default=4), p.add_argument("--score"))),
    "pitch-energy": (pitch_energy, lambda p: (p.add_argument("first", type=int), p.add_argument("last", type=int), p.add_argument("notes", nargs="+"))),
    "fine-spec": (fine_spec, lambda p: (p.add_argument("bar", type=int), p.add_argument("beat0", type=float), p.add_argument("beat1", type=float),
                                        p.add_argument("notes", nargs="+"))),
    "midi-dump": (midi_dump, lambda p: (p.add_argument("file"), p.add_argument("first", type=int, nargs="?"), p.add_argument("last", type=int, nargs="?"))),
    "figure-fit": (figure_fit, lambda p: (p.add_argument("bars"), p.add_argument("beat0"), p.add_argument("beat1"))),
    "skeleton": (skeleton, lambda p: (p.add_argument("out"), p.add_argument("--instrument", default="accordion"))),
    "check": (check, lambda p: (p.add_argument("score"), p.add_argument("--worst", type=int, default=25),
                                p.add_argument("--no-images", action="store_true"))),
    "render": (render, lambda p: (p.add_argument("score"), p.add_argument("outprefix"))),
}
NO_SONG = {"ref-dump"}


def passthrough(argv):
    if not argv or argv[0] in ("-h", "--help") or (argv[0] not in TOOLS and argv[0] not in NO_SONG):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    name, rest = argv[0], argv[1:]
    ap = argparse.ArgumentParser(prog=f"amt tool {name}")
    if name == "ref-dump":
        ap.add_argument("file")
        ap.add_argument("--transpose", type=int, default=0)
        ap.add_argument("--part", type=int, default=0)
        ref_dump(ap.parse_args(rest))
        return 0
    fn, add = TOOLS[name]
    ap.add_argument("song", help="the song folder (or its song.json)")
    add(ap)
    fn(ap.parse_args(rest))
    return 0


if __name__ == "__main__":
    sys.exit(passthrough(sys.argv[1:]))
