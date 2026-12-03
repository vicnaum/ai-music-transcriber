"""Benchmark several score candidates (MusicXML) of the same song against the recording's raw notes.

usage: python -m stem2score.compare SONG.json NAME=SCORE.musicxml[@offset_beats] [...]
Each MusicXML is played back as music21 sees it (first measure = the song's first measure, or shifted
by @offset_beats), on the song's beat grid. Then:
  matched / lost / extra   raw melody notes vs written notes (same pitch, within 0.35 beat)
  distortion               onset error relative to neighbours (median / p90 ms; runs excluded)
  readability              notes, tuplet notes, 32nd-or-shorter notes, grace notes, ties
"""
import json
import sys
from pathlib import Path

import numpy as np
from music21 import converter

from .grid import load_song


def written_notes(path, shift):
    s = converter.parse(path).toSoundingPitch()  # transposing instruments (guitar sounds an octave lower)
    out, stats = [], dict(notes=0, tuplets=0, short=0, graces=0, ties=0)
    allnotes = [(n, p) for p in s.parts for n in p.flatten().notes]
    for n, p in allnotes:
        off = float(n.getOffsetInHierarchy(p)) + shift
        if n.duration.isGrace:
            stats["graces"] += 1
            continue
        stats["notes"] += 1
        if n.duration.tuplets:
            stats["tuplets"] += 1
        if 0 < n.quarterLength <= 0.125:
            stats["short"] += 1
        if n.tie is not None and n.tie.type in ("stop", "continue"):
            stats["ties"] += 1
            continue
        for pt in n.pitches:
            out.append((off, pt.midi))
    return out, stats


def main():
    song = sys.argv[1]
    cfg, grid = load_song(song)
    raw = [n for n in json.load(open(Path(cfg["work_dir"]) / "notes.json"))["notes"] if n["kind"] == "mel"]
    rb = [(grid.beat_of(n["s"]), n["p"]) for n in raw]
    fast = {i for i in range(len(rb)) if (i + 1 < len(rb) and raw[i + 1]["s"] - raw[i]["s"] < 0.16)
            or (i > 0 and raw[i]["s"] - raw[i - 1]["s"] < 0.16)}
    bl = grid.beat_len(grid.bar_start_beat(1)) * 1000
    print(f"{'candidate':22s} {'matched':>8s} {'lost':>5s} {'extra':>6s} {'dist_med':>9s} {'dist_p90':>9s} "
          f"{'notes':>6s} {'tuplet':>6s} {'<=32nd':>7s} {'grace':>6s} {'ties':>5s}")
    for arg in sys.argv[2:]:
        name, spec = arg.split("=", 1)
        shift = 0.0
        auto = False
        if "@" in spec:
            spec, sh = spec.rsplit("@", 1)
            auto = sh == "auto"
            shift = 0.0 if auto else float(sh)
        try:
            wn, st = written_notes(spec, shift)
            if auto:  # best whole-16th shift by number of pitch matches
                def score(sh):
                    S = {(round((x + sh) * 4), p) for x, p in wn}
                    return sum(1 for b, p in rb if (round(b * 4), p) in S or (round(b * 4) - 1, p) in S or (round(b * 4) + 1, p) in S)
                shift = max((k / 4 for k in range(-1600, 1601)), key=score)
                wn = [(x + shift, p) for x, p in wn]
                name = f"{name}@{shift:g}"
        except Exception as e:  # noqa
            print(f"{name:22s} could not read: {e}")
            continue
        used, devs, lost = set(), [], 0
        for i, (b, p) in enumerate(rb):
            c = [j for j, (x, pp) in enumerate(wn) if pp == p and abs(x - b) < 0.35 and j not in used]
            if not c:
                lost += 1
                continue
            j = min(c, key=lambda j: abs(wn[j][0] - b))
            used.add(j)
            if i not in fast:
                devs.append((b, b - wn[j][0]))
        dist = [abs(d - np.median([dd for bb, dd in devs if abs(bb - b) <= 1.0])) * bl for b, d in devs]
        extra = len(wn) - len(used)
        print(f"{name:22s} {len(used):8d} {lost:5d} {extra:6d} {np.median(dist):8.0f}ms {np.percentile(dist, 90):8.0f}ms "
              f"{st['notes']:6d} {st['tuplets']:6d} {st['short']:7d} {st['graces']:6d} {st['ties']:5d}")


if __name__ == "__main__":
    main()
