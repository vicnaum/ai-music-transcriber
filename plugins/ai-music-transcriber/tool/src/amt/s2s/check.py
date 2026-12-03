"""Check an edited score text against the recording's raw notes (guardrails for AI / human edits).

usage: python -m stem2score.check SONG.json SCORE.txt [--bars A-B] [--verbose]
Reports per bar (only bars with findings unless --verbose):
  syntax/length  each voice line must add up to the bar (else the bar is reported as BROKEN)
  missing        raw melody/grace notes with no written note of the same pitch within 0.35 beat
                 (graces may be written as graces or as short notes)
  extra          written notes with no raw note of the same pitch within 0.35 beat (needs a reason)
  timing         written onsets vs raw onsets, after removing the bar's median offset (ms)
Exit summary: totals, so an editor can compare versions.
"""
import argparse
import json
import re
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
from music21 import pitch as m21pitch

from .grid import load_song
from .notation import BASE, TOK


def parse_lines(path):
    out = {}
    for raw in open(path, encoding="utf-8"):
        line = raw.split("%", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        head, body = line.split(":", 1)
        m = re.match(r"^m(\d+)(v2)?$", head.strip())
        out.setdefault(int(m.group(1)), {})[2 if m.group(2) else 1] = body.split()
    return out


def events(tokens):
    """tokens -> list of (beat_offset, dur, [pitches], grace) with ties joined; or raise ValueError."""
    t = Fraction(0)
    ev = []
    tied = {}
    for tok in tokens:
        m = TOK.match(tok)
        if not m:
            raise ValueError(f"bad token {tok!r}")
        d, dot, trip, what, flags = m.groups()
        dur = BASE[d] * (Fraction(3, 2) if dot else 1) * (Fraction(2, 3) if trip else 1)
        if what != "r":
            ps = [m21pitch.Pitch(p[0] + p[1:].replace("b", "-")).midi for p in what.split("+")]
            if d == "g":
                ev.append([t, Fraction(0), ps, True])
            else:
                cont = [p for p in ps if p in tied]
                new = [p for p in ps if p not in tied]
                for p in cont:
                    tied[p][1] += dur
                if new:
                    e = [t, dur, new, False]
                    ev.append(e)
                    for p in new:
                        tied[p] = e
                tied = {p: tied[p] for p in ps} if "~" in flags else {}
        else:
            tied = {}
        t += dur
    return ev, t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("score")
    ap.add_argument("--bars", default=None)
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    notes = json.load(open(Path(cfg["work_dir"]) / "notes.json"))["notes"]
    lines = parse_lines(a.score)
    b_lo, b_hi = (map(int, a.bars.split("-")) if a.bars else (0, grid.bars))
    bl = grid.beat_len(grid.bar_start_beat(1)) * 1000
    tot = dict(broken=0, missing=0, extra=0)
    tim_all = []
    first = 0 if grid.pickup else 1
    # 1. the whole written score as one stream per voice (ties carry over bar lines)
    written, broken = [], {}
    for v in (1, 2):
        tied = {}
        for bar in range(first, grid.bars + 1):
            toks = lines.get(bar, {}).get(v)
            b0 = grid.bar_start_beat(bar)
            if toks is None:
                tied = {}
                continue
            t = Fraction(0)
            for tok in toks:
                m = TOK.match(tok)
                if not m:
                    broken.setdefault(bar, []).append(f"v{v}: bad token {tok!r}")
                    continue
                d, dot, trip, what, flags = m.groups()
                dur = BASE[d] * (Fraction(3, 2) if dot else 1) * (Fraction(2, 3) if trip else 1)
                if what != "r":
                    ps = [m21pitch.Pitch(x[0] + x[1:].replace("b", "-")).midi for x in what.split("+")]
                    if d == "g":
                        written.append([b0 + float(t), ps[0], True, v])
                        for x in ps[1:]:
                            written.append([b0 + float(t), x, True, v])
                    else:
                        for x in ps:
                            if x not in tied:
                                written.append([b0 + float(t), x, False, v])
                        tied = {x: 1 for x in ps} if "~" in flags else {}
                else:
                    tied = {}
                t += dur
            if t != grid.measure_beats(bar):
                broken.setdefault(bar, []).append(f"v{v}: {float(t):g} beats, want {grid.measure_beats(bar)}")
    # 2. match raw <-> written over the whole piece
    raw = [(grid.beat_of(n["s"]), n["p"], n["kind"]) for n in notes]
    used = set()
    per_bar = {}
    for rb, p, kind in raw:
        c = [i for i, w in enumerate(written) if w[1] == p and abs(w[0] - rb) < 0.35 and i not in used]
        bar = grid.bar_of_beat(rb + 0.02)
        d = per_bar.setdefault(bar, dict(miss=[], devs=[], extra=[]))
        if c:
            i = min(c, key=lambda i: abs(written[i][0] - rb))
            used.add(i)
            if kind != "grace" and not written[i][2]:
                d["devs"].append(rb - written[i][0])
        elif kind != "harm":
            d["miss"].append(f"{rb - grid.bar_start_beat(bar) + 1:.2f}:{p}")
    for i, w in enumerate(written):
        if i not in used:
            bar = grid.bar_of_beat(w[0] + 0.001)
            per_bar.setdefault(bar, dict(miss=[], devs=[], extra=[]))["extra"].append(
                f"{w[0] - grid.bar_start_beat(bar) + 1:.2f}:{w[1]}")
    # 3. report
    for bar in range(max(first, b_lo), b_hi + 1):
        msgs = [f"BROKEN {x}" for x in broken.get(bar, [])]
        if broken.get(bar):
            tot["broken"] += 1
        d = per_bar.get(bar, dict(miss=[], devs=[], extra=[]))
        if d["miss"]:
            msgs.append(f"missing raw notes {d['miss']}")
            tot["missing"] += len(d["miss"])
        if d["extra"]:
            msgs.append(f"extra written notes {d['extra']}")
            tot["extra"] += len(d["extra"])
        if d["devs"]:
            med = float(np.median(d["devs"]))
            tim = [abs(x - med) * bl for x in d["devs"]]
            tim_all += tim
            if max(tim) > 75:
                msgs.append(f"timing: worst {max(tim):.0f} ms off the recording (relative to the bar's feel)")
        if msgs or a.verbose:
            print(f"bar {bar}: " + ("; ".join(msgs) if msgs else "ok"))
    t = np.array(tim_all) if tim_all else np.zeros(1)
    print(f"TOTAL: broken bars {tot['broken']}, missing notes {tot['missing']}, extra notes {tot['extra']}, "
          f"timing median {np.median(t):.0f} ms / p90 {np.percentile(t, 90):.0f} ms (pitches as MIDI numbers)")
    sys.exit(1 if tot["broken"] else 0)


if __name__ == "__main__":
    main()
