"""Tempo-bent MusicXML: hidden tempo marks so that MuseScore's playback follows the recording's real
timing while the written rhythm stays clean.

MuseScore 4 plays hidden <sound tempo="..."/> directions at any position (tested 2026-12-03); it
ignores per-note attack/release offsets. So: each melody note of the quantized score is an anchor
(score position -> the time the player really started it); between two anchors the tempo is constant
and chosen so that playback reaches the next anchor exactly on time. The marks sit at score positions,
so notes can be edited or replaced and everything after stays aligned with the recording / backing.

usage: python -m stem2score.tempomap SONG.json --version v5 [--min-gap 0.25] [--clip 40,220]
writes out_dir/<version>/score_tempo.musicxml (and a report of the tempo range)
"""
import argparse
import json
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from .grid import load_song
from . import score as S


def anchors(cfg, grid, version):
    """(score tick, real seconds) for each melody onset, from the same quantization as the score."""
    wd = Path(cfg["work_dir"])
    notes = json.load(open(wd / "notes.json"))["notes"]
    P = dict(S.P0, **cfg.get("score", {}))
    v1, v2, grids, rep = S.quantize(notes, grid, P, {})
    out = [(e["on"], e["src"]["s"]) for e in v1 if "src" in e]
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--version", required=True)
    ap.add_argument("--min-gap", type=float, default=0.25, help="beats: anchors closer than this are merged")
    ap.add_argument("--clip", default="40,220")
    a = ap.parse_args()
    lo, hi = map(float, a.clip.split(","))
    cfg, grid = load_song(a.song)
    od = Path(cfg["out_dir"]) / a.version
    anc = anchors(cfg, grid, a.version)
    # start anchor: bar 1 downbeat at its grid time; thin out anchors closer than min_gap
    b1 = grid.bar_start_beat(1) * S.TPB
    pts = [(b1, grid.bar_time(1))] if not anc or anc[0][0] > b1 else []
    for t, s in anc:
        if pts and (t - pts[-1][0]) < a.min_gap * S.TPB:
            continue
        if pts and s <= pts[-1][1]:
            continue
        pts.append((t, s))
    tempos = []  # (tick, bpm)
    for (t0, s0), (t1, s1) in zip(pts, pts[1:]):
        bpm = (t1 - t0) / S.TPB / (s1 - s0) * 60
        tempos.append((t0, min(hi, max(lo, bpm))))
    if pts:
        tempos.append((pts[-1][0], grid_bpm(grid)))  # after the last anchor: the grid tempo
    # insert into the score's MusicXML: before the voice-1 note at that position (or as a lone direction)
    tree = ET.parse(od / "score.musicxml")
    root = tree.getroot()
    part = root.find("part")
    divisions = None
    want = {}
    for tick, bpm in tempos:
        bar = grid.bar_of_beat(tick / S.TPB)
        off = Fraction(tick - grid.bar_start_beat(bar) * S.TPB, S.TPB)  # quarter notes into the bar
        want.setdefault(bar, []).append((off, bpm))
    placed = 0
    for meas in part.findall("measure"):
        n = int(meas.get("number"))
        d = meas.find("attributes/divisions")
        if d is not None:
            divisions = int(d.text)
        if n not in want:
            continue
        pos = Fraction(0)
        items = list(meas)
        todo = sorted(want[n])
        new_children = []
        for el in items:
            if el.tag == "note" and el.find("grace") is None and el.find("chord") is None:
                voice = el.findtext("voice", "1")
                while todo and voice == "1" and todo[0][0] <= pos:
                    new_children.append(tempo_dir(todo.pop(0)[1]))
                    placed += 1
                if voice == "1":
                    pos += Fraction(int(el.findtext("duration", "0")), divisions)
            elif el.tag == "backup":
                pos -= Fraction(int(el.findtext("duration", "0")), divisions)
            elif el.tag == "forward":
                pos += Fraction(int(el.findtext("duration", "0")), divisions)
            new_children.append(el)
        for off, bpm in todo:  # anything left (end of the bar)
            new_children.append(tempo_dir(bpm))
            placed += 1
        for el in items:
            meas.remove(el)
        for el in new_children:
            meas.append(el)
    out = od / "score_tempo.musicxml"
    tree.write(out, encoding="UTF-8", xml_declaration=True)
    bp = [b for _, b in tempos]
    print(f"wrote {out}: {placed} hidden tempo marks, tempo range {min(bp):.0f}-{max(bp):.0f} bpm "
          f"(median {sorted(bp)[len(bp) // 2]:.0f})")


def grid_bpm(grid):
    return 60.0 / grid.beat_len(grid.bar_start_beat(1))


def tempo_dir(bpm):
    d = ET.Element("direction")
    s = ET.SubElement(d, "sound")
    s.set("tempo", f"{bpm:.2f}")
    return d


if __name__ == "__main__":
    main()
