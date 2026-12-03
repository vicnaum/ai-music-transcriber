"""Chords per bar (half-bar resolution) from a chord-segment JSON (tsumugi beat/chord model on the
backing track). usage: python -m stem2score.chords SONG.json CHORDS.json OUT_bars.json"""
import json
import sys

from .grid import load_song


def label(c):
    if c in ("N", "X"):
        return "N"
    root, _, q = c.partition(":")
    q = q or "maj"
    q = {"maj": "", "min": "m", "m": "m", "7": "7", "m7": "m7", "maj7": "maj7", "hdim7": "m7b5", "dim": "dim",
         "dim7": "dim7", "sus4": "sus4", "min7": "m7", "aug": "+"}.get(q.split("/")[0], q.split("/")[0])
    return root + q + ("/" + c.split("/")[1] if "/" in c and ":" not in c.split("/")[1] else "")


def main():
    cfg, grid = load_song(sys.argv[1])
    segs = json.load(open(sys.argv[2], encoding="utf-8")).get("chords") or []
    out = {}
    parts = 2 if grid.meter % 2 == 0 else 1  # half bars in 2/4, 4/4, 6/4; one chord per bar in 3/4, 5/4

    def overlap(sg, t0, t1):
        return max(0.0, min(t1, sg["end"]) - max(t0, sg["start"]))
    for bar in range(1, grid.bars + 1):
        halves = []
        for h in range(parts):
            t0 = grid.time_of(grid.bar_start_beat(bar) + h * grid.meter / parts)
            t1 = grid.time_of(grid.bar_start_beat(bar) + (h + 1) * grid.meter / parts)
            best = max(segs, key=lambda sg: overlap(sg, t0, t1), default=None)
            halves.append(label(best["chord"]) if best is not None and overlap(best, t0, t1) > 0 else "N")
        out[bar] = halves if len(halves) == 1 or halves[0] != halves[1] else halves[:1]
    json.dump(out, open(sys.argv[3], "w", encoding="utf-8"), indent=0)
    for b0 in range(1, grid.bars + 1, 8):
        print(" | ".join(f"{b}:{' '.join(out[b])}" for b in range(b0, min(b0 + 8, grid.bars + 1))))


if __name__ == "__main__":
    main()
