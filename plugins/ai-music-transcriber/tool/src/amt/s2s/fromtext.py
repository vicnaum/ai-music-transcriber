"""Everything from an (edited) score text: MusicXML, quantized MIDI with the recording's volumes, and
the tempo-bent MusicXML whose playback follows the recording. Use after AI or hand edits.

Each written note is matched to the recording's raw note (same pitch, nearest onset within 0.35 beat):
  - its MIDI velocity is the raw note's loudness (unmatched notes: the median velocity)
  - voice-1 matches are the tempo anchors (score position -> real time); new or moved notes simply
    take the tempo around them
usage: python -m stem2score.fromtext SONG.json SCORE.txt OUTDIR
writes OUTDIR/score.musicxml, quantized.mid, score_tempo.musicxml
"""
import json
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from music21 import pitch as m21pitch

from .grid import load_song
from .notation import BASE, TOK, txt_to_musicxml
from .check import parse_lines
from .score import write_midi
from .tempomap import tempo_dir, grid_bpm


def written_events(lines, grid):
    """[(start_beat, end_beat, midi, voice, grace)] with ties joined across bars."""
    out = []
    first = 0 if grid.pickup else 1
    for v in (1, 2):
        open_ = {}
        for bar in range(first, grid.bars + 1):
            toks = lines.get(bar, {}).get(v)
            b0 = grid.bar_start_beat(bar)
            if toks is None:
                open_ = {}
                continue
            t = Fraction(0)
            for tok in toks:
                d, dot, trip, what, flags = TOK.match(tok).groups()
                dur = BASE[d] * (Fraction(3, 2) if dot else 1) * (Fraction(2, 3) if trip else 1)
                if what != "r":
                    ps = [m21pitch.Pitch(x[0] + x[1:].replace("b", "-")).midi for x in what.split("+")]
                    if d == "g":
                        for p in ps:
                            out.append([b0 + float(t) - 0.08, b0 + float(t), p, v, True])
                    else:
                        for p in ps:
                            if p in open_:
                                open_[p][1] = b0 + float(t + dur)
                            else:
                                e = [b0 + float(t), b0 + float(t + dur), p, v, False]
                                out.append(e)
                                open_[p] = e
                        open_ = {p: open_[p] for p in ps} if "~" in flags else {}
                else:
                    open_ = {}
                t += dur
    return sorted(out)


def main():
    song, txt, outdir = sys.argv[1:4]
    cfg, grid = load_song(song)
    od = Path(outdir)
    od.mkdir(parents=True, exist_ok=True)
    txt_to_musicxml(txt, od / "score.musicxml", cfg, grid)
    raw = json.load(open(Path(cfg["work_dir"]) / "notes.json"))["notes"]
    rb = [(grid.beat_of(n["s"]), n) for n in raw]
    ev = written_events(parse_lines(txt), grid)
    vels = sorted(n["vel"] for n in raw)
    vmed = vels[len(vels) // 2]
    used, anchors, tracks = set(), [], {1: [], 2: []}
    for s, e, p, v, g in ev:
        c = [i for i, (b, n) in enumerate(rb) if n["p"] == p and abs(b - s) < 0.35 and i not in used]
        vel = vmed
        if c:
            i = min(c, key=lambda i: abs(rb[i][0] - s))
            used.add(i)
            vel = rb[i][1]["vel"]
            if v == 1 and not g:
                anchors.append((s, rb[i][1]["s"]))
        tracks[v].append((grid.time_of(s), grid.time_of(e), p, vel))
    write_midi(od / "quantized.mid", grid, [("voice 1", tracks[1]), ("voice 2", tracks[2])],
               cfg.get("instrument", {}).get("gm_program", 0))
    # tempo-bent MusicXML: piecewise-constant tempo through the anchors (merge anchors < 1/4 beat apart)
    anchors.sort()
    b1 = grid.bar_start_beat(1)
    pts = [] if anchors and anchors[0][0] <= b1 else [(b1, grid.bar_time(1))]
    for b, s in anchors:
        if pts and (b - pts[-1][0] < 0.25 or s <= pts[-1][1]):
            continue
        pts.append((b, s))
    tempos = [(b0, min(220.0, max(40.0, (b1_ - b0) / (s1 - s0) * 60))) for (b0, s0), (b1_, s1) in zip(pts, pts[1:])]
    tempos.append((pts[-1][0], grid_bpm(grid)))
    tree = ET.parse(od / "score.musicxml")
    part = tree.getroot().find("part")
    want = {}
    for b, bpm in tempos:
        bar = grid.bar_of_beat(b + 1e-6)
        want.setdefault(bar, []).append((Fraction(b - grid.bar_start_beat(bar)).limit_denominator(48), bpm))
    divisions, placed = None, 0
    for meas in part.findall("measure"):
        n = int(meas.get("number"))
        d = meas.find("attributes/divisions")
        if d is not None:
            divisions = int(d.text)
        if n not in want:
            continue
        pos, todo, items, new = Fraction(0), sorted(want[n]), list(meas), []
        for el in items:
            if el.tag == "note" and el.find("grace") is None and el.find("chord") is None:
                if el.findtext("voice", "1") == "1":
                    while todo and todo[0][0] <= pos + Fraction(1, 96):
                        new.append(tempo_dir(todo.pop(0)[1]))
                        placed += 1
                    pos += Fraction(int(el.findtext("duration", "0")), divisions)
            elif el.tag == "backup":
                pos -= Fraction(int(el.findtext("duration", "0")), divisions)
            elif el.tag == "forward":
                pos += Fraction(int(el.findtext("duration", "0")), divisions)
            new.append(el)
        new += [tempo_dir(bpm) for _, bpm in todo]
        placed += len(todo)
        for el in items:
            meas.remove(el)
        for el in new:
            meas.append(el)
    tree.write(od / "score_tempo.musicxml", encoding="UTF-8", xml_declaration=True)
    print(f"wrote {od / 'score.musicxml'}, quantized.mid ({len(used)} of {len(ev)} written notes matched to the "
          f"recording), score_tempo.musicxml ({placed} hidden tempo marks)")


if __name__ == "__main__":
    main()
