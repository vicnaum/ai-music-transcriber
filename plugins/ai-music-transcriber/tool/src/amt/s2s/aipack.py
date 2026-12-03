"""Per-bar package for the AI cleanup pass: for every bar, the chords (detected from the backing), the
current score text line(s), the raw detected notes (exact beat positions, lengths, volumes, kind),
the round-trip distortion of the current version and the reviewer's last comment.

usage: python -m stem2score.aipack SONG.json --version v5 --chords BARS.json [--review REVIEW.json] OUT.md
"""
import argparse
import json
from pathlib import Path

from .grid import load_song
from .regress import lines as score_lines

N = "C C# D D# E F F# G G# A Bb B".split()


def nm(p):
    return f"{N[p % 12]}{p // 12 - 1}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("out")
    ap.add_argument("--version", required=True)
    ap.add_argument("--chords", required=True)
    ap.add_argument("--review", default=None)
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    od = Path(cfg["out_dir"]) / a.version
    notes = json.load(open(Path(cfg["work_dir"]) / "notes.json"))["notes"]
    chords = json.load(open(a.chords))
    marks = json.load(open(a.review))["marks"] if a.review else {}
    sc = score_lines(od / "score.txt")
    secs = cfg.get("sections", {})
    out = [f"# {cfg.get('title', '')} — per-bar data for {a.version}",
           f"grid: {grid.meter}/4, bar 1 at {grid.bar_time(1):.3f} s, pickup beats {grid.pickup}; beats in a bar are 1..{grid.meter}.",
           "raw notes: `beat pitch len vel kind` — beat = position in the bar (1.00 = downbeat, 4.50 = last 8th), "
           "len in beats, vel 25-120 = loudness in the recording, kind mel|grace|harm (harm = second voice); "
           "'!' = no note detector confirmed it (doubtful). Positions are exact (10 ms), the player lays back/pushes.",
           ""]
    for bar in range(0 if grid.pickup else 1, grid.bars + 1):
        b0 = grid.bar_start_beat(bar)
        nb = grid.measure_beats(bar)
        t0, t1 = grid.time_of(b0), grid.time_of(b0 + nb)
        ns = sorted((n for n in notes if t0 - 0.03 <= n["s"] < t1 - 0.03), key=lambda n: (n["s"], -n["p"]))
        head = f"## bar {bar}" + (f"  — {secs[str(bar)]}" if str(bar) in secs else "")
        out.append(head)
        if str(bar) in chords:
            out.append(f"chords: {' | '.join(chords[str(bar)])}")
        mk = marks.get(str(bar), {})
        if mk.get("status") == "bad":
            out.append(f"reviewer (earlier version): BAD — {mk.get('comment', '')}")
        l1, l2 = sc.get(bar, ["", ""])
        out.append(f"score now: `m{bar}: {l1}`" + (f"  voice 2: `m{bar}v2: {l2}`" if l2 else ""))
        raw = []
        for n in ns:
            beat = grid.beat_of(n["s"]) - b0 + (1 if bar else grid.meter - grid.pickup + 1)
            ln = grid.beat_of(n["e"]) - grid.beat_of(n["s"])
            raw.append(f"{beat:.2f} {nm(n['p'])} {ln:.2f} {n['vel']} {n['kind']}{n['flag']}")
        out.append("raw: " + (" · ".join(raw) if raw else "(silence)"))
        out.append("")
    Path(a.out).write_text("\n".join(out) + "\n")
    print("wrote", a.out)


if __name__ == "__main__":
    main()
