"""Round-trip check: does the quantized score keep the raw performance's rhythm?

usage: python -m stem2score.roundtrip SONG.json RAW.mid QUANTIZED.mid [--worst 25]
For every raw melody note, its quantized counterpart (same pitch, nearest onset within 0.35 beat) is
found. dev = raw_beat - quantized_beat. A constant offset (the player dragging a phrase) is fine; what
breaks the rhythm is a note moved relative to its neighbours, so
  distortion_i = |dev_i - median(dev over the notes within +-1 beat)|        (beats)
  lost         = raw notes without a counterpart (merged, turned into graces, dropped)
Also reports the swing of 8th pairs (where off-beat 8ths fall, relative to the local beat) and the
worst bars by mean distortion (ms).
"""
import argparse
import json

import numpy as np
import pretty_midi

from .grid import load_song


def notes(path, tracks=None):
    m = pretty_midi.PrettyMIDI(str(path))
    out = []
    for k, i in enumerate(m.instruments):
        if tracks is not None and i.name not in tracks:
            continue
        out += [(n.start, n.end, n.pitch) for n in i.notes]
    return sorted(out)


def analyse(grid, raw, q):
    rb = [(grid.beat_of(s), p) for s, e, p in raw]
    qb = [(grid.beat_of(s), p) for s, e, p in q]
    devs, lost = [], []
    for b, p in rb:
        c = [x for x, pp in qb if pp == p and abs(x - b) < 0.35]
        if c:
            x = min(c, key=lambda x: abs(x - b))
            devs.append((b, b - x))
        else:
            lost.append(b)
    dist = []
    for b, d in devs:
        w = [dd for bb, dd in devs if abs(bb - b) <= 1.0]
        dist.append((b, abs(d - float(np.median(w)))))
    return devs, dist, lost


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("raw")
    ap.add_argument("q")
    ap.add_argument("--worst", type=int, default=25)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    raw = notes(a.raw, {"melody"})
    # notes of fast runs are written evenly on purpose: leave them out of the distortion measure
    rs = [n[0] for n in raw]
    fast = set()
    for i in range(len(raw)):
        if (i + 1 < len(raw) and rs[i + 1] - rs[i] < 0.16) or (i > 0 and rs[i] - rs[i - 1] < 0.16):
            fast.add(i)
    print(f"(leaving out {len(fast)} notes of fast runs)")
    raw = [n for i, n in enumerate(raw) if i not in fast]
    q = notes(a.q)
    devs, dist, lost = analyse(grid, raw, q)
    bl = grid.beat_len(grid.bar_start_beat(1))
    d = np.array([x for _, x in dist])
    print(f"raw melody notes {len(raw)}, matched {len(devs)}, lost {len(lost)}")
    print(f"distortion: median {1000 * np.median(d) * bl:.0f} ms, mean {1000 * d.mean() * bl:.0f} ms, "
          f"notes > 1/16 beat off their neighbours: {np.mean(d > 0.0625):.0%}, > 1/8 beat: {np.mean(d > 0.125):.0%}")
    # swing: off-beat onsets near the 8th, relative to the local median position of on-beat notes
    frac = [((b + 0.5) % 1) - 0.5 for b, _ in [(grid.beat_of(s), p) for s, e, p in raw]]
    off = [f + 0.5 if f < 0 else f for f in frac]
    offb = [f for f in off if 0.35 < f < 0.7]
    print(f"off-beat 8ths ({len(offb)}): median position {np.median(offb):.3f} of the beat (0.5 = straight, 0.667 = full swing)")
    bars = {}
    for b, x in dist:
        bars.setdefault(grid.bar_of_beat(b), []).append(x)
    for b in lost:
        bars.setdefault(grid.bar_of_beat(b), []).append(0.25)
    worst = sorted(((np.mean(v), k) for k, v in bars.items()), reverse=True)[:a.worst]
    print("worst bars (mean distortion ms, lost notes count as 1/4 beat):")
    print("  " + "  ".join(f"{k}:{1000 * v * bl:.0f}" for v, k in worst))
    if a.json:
        json.dump({str(k): float(np.mean(v)) for k, v in bars.items()}, open(a.json, "w"))


if __name__ == "__main__":
    main()
