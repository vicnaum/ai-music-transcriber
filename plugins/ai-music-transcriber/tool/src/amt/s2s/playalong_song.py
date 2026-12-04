"""Make a playalong generator song folder (playalong-song/0.2, see playalong/README.md) from a stem2score
song: score text -> score.musicxml with chord symbols, song.json, timing.json, minus/plus audio.

usage: python -m stem2score.playalong_song SONG.json SCORE.txt CHORDS_BARS.json OUT_DIR [--plus PLUS.wav]
  [--sections "Intro:1-4,Chorus 1:5-36,..."] [--artist TEXT] [--key "A minor"]
The generator wants bars 1..N in one x/4 meter from bar 1: an empty pickup measure is dropped (a non-empty
one is an error for now). Count-in: the beats of one bar before bar 1 (visual only; no clicks are added).
"""
import argparse
import json
import subprocess
from pathlib import Path

import soundfile as sf

from .grid import Grid, load_song
from .notation import txt_to_musicxml
from ..tools import require


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("score")
    ap.add_argument("chords")
    ap.add_argument("out")
    ap.add_argument("--plus", default=None)
    ap.add_argument("--sections", default=None)
    ap.add_argument("--artist", default="")
    ap.add_argument("--key", default="")
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    lines = [l for l in open(a.score, encoding="utf-8")]
    m0 = [l for l in lines if l.startswith("m0:") or l.startswith("m0v2:")]
    sounding = any(not t.endswith(":r") for l in m0 for t in l.split("%")[0].split(":", 1)[1].split())
    import numpy as _np
    import re as _re
    chords = json.load(open(a.chords, encoding="utf-8"))
    txt = out / "score.txt"
    if not sounding:  # an empty pickup (any rests) is dropped
        shift_bars = 0
        txt.write_text("".join(l for l in lines if l not in m0), encoding="utf-8")
        first_beat = grid.pickup
    else:
        # a pickup with notes becomes a full first bar (rests, then the pickup); every bar number moves up by one
        shift_bars = 1
        pad = " ".join(["q:r"] * (grid.meter - grid.pickup))
        out_lines = []
        for l in lines:
            mo = _re.match(r"^m(\d+)(v2)?:(.*)$", l.rstrip("\n"))
            if not mo:
                out_lines.append(l)
                continue
            n, v, body = int(mo.group(1)), mo.group(2) or "", mo.group(3)
            if n == 0:
                body = " " + pad + " " + body.strip()
            out_lines.append(f"m{n + 1}{v}:{body}\n")
        txt.write_text("".join(out_lines), encoding="utf-8")
        chords = {str(int(k) + 1): v for k, v in chords.items()}
        first_beat = grid.pickup - grid.meter
        print("VIDEO_BAR_OFFSET 1: the pickup has notes, so it is a full first bar in the video; "
              "video bar numbers are one higher than the score's")
    nbars = grid.bars + shift_bars
    beat_t = [grid.time_of(first_beat + k) for k in range(nbars * grid.meter + grid.meter + 1)]
    d0 = beat_t[1] - beat_t[0]
    lead = 0.0
    if shift_bars or beat_t[0] < 0:  # make room before the first bar (for the count-in) by delaying the audio
        lead = max(0.0, 0.5 + grid.meter * d0 - beat_t[0])
    lead = round(lead, 3)
    bt = [t + lead for t in beat_t]
    g1 = Grid(bt, grid.meter, 0, nbars)
    txt_to_musicxml(txt, out / "score.musicxml", cfg, g1, chords=chords)
    bars = []
    for n in range(1, nbars + 1):
        b0 = (n - 1) * grid.meter
        bars.append(dict(n=n, t0=round(bt[b0], 4), t1=round(bt[b0 + grid.meter], 4),
                         beats=[round(bt[b0 + k], 4) for k in range(grid.meter)]))
    d = bt[1] - bt[0]
    count_in = [dict(t=round(bt[0] - (grid.meter - k) * d, 4), label=str(k + 1)) for k in range(grid.meter)
                if bt[0] - (grid.meter - k) * d >= 0]

    def audio_in(src, dst):
        cmd = [str(require("ffmpeg")), "-v", "error", "-y", "-i", src]
        if lead > 0:  # room for the count-in before the first bar
            ms = int(round(lead * 1000))
            cmd += ["-af", f"adelay={ms}:all=1"]
        subprocess.run(cmd + [str(dst)], check=True)
    audio_in(cfg["backing"], out / "minus.wav")
    audio = {"minus": "minus.wav"}
    if a.plus:
        audio_in(a.plus, out / "plus.wav")
        audio["plus"] = "plus.wav"
    dur = sf.info(str(out / "minus.wav")).duration
    json.dump(dict(audio="minus.wav", meter=grid.meter, note="bar grid measured by stem2score (constant tempo); count-in = the beats of one bar "
                   "before bar 1, shown only (the recording has no clicks)", count_in=count_in, bars=bars,
                   end=round(dur, 3), fade_out=0.0), open(out / "timing.json", "w"), indent=1)
    sections = []
    if a.sections:
        if a.sections.lstrip().startswith("["):  # JSON [[name, first, last], ...] (names may contain commas)
            items = [(str(n), int(f), int(l)) for n, f, l in json.loads(a.sections)]
        else:  # "Name:1-4,Name 2:5-36"
            items = []
            for item in a.sections.split(","):
                name, rng = item.rsplit(":", 1)
                f, l = map(int, rng.split("-"))
                items.append((name, f, l))
        for name, f, l in items:
            f, l = (1 if f == 1 else f + shift_bars), l + shift_bars
            sections.append(dict(name=name.strip(), first=f, last=l))
    song = {"format": "playalong-song/0.2", "title": cfg.get("title", "").split(" — ")[0], "artist": a.artist,
            "instrument": cfg.get("instrument", {}).get("name", ""), "key": a.key, "score": "score.musicxml",
            "audio": audio, "sections": sections, "chord_spelling": cfg.get("chord_spelling", "standard"), "video": {"size": [1920, 1080]},
            "plus": {"program": int(cfg.get("instrument", {}).get("gm_program", 21))},
            "arrangement": f"{cfg.get('instrument', {}).get('name', 'solo')} part transcribed from the recording (stem2score + AI transcriber, LilyPond), "
                           "written as it sounds; chords detected from the backing track"}
    json.dump(song, open(out / "song.json", "w"), indent=1, ensure_ascii=False)
    # for `amt video-bar`: video bar n = score bar n - bar_offset
    json.dump({"bar_offset": shift_bars}, open(out / "amt.json", "w"), indent=1)
    print("wrote", out)


if __name__ == "__main__":
    main()
