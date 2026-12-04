"""Add the recording's feel to ANY MusicXML score of the song (e.g. an AI- or hand-written, straightened
score) by hidden tempo marks, using a sequence alignment of written notes to recorded notes.

Written melody notes (top voice, no graces) and the recording's melody notes are aligned by order and
pitch (Needleman-Wunsch: same pitch costs the timing difference, a different pitch costs more, skipping
a note costs a gap penalty; only pairs within +-2 beats are considered). Matched pairs whose timing
differs by less than --max-shift beats become tempo anchors (score beat -> real seconds); between two
anchors the tempo is constant, so playback hits each anchor on time. Notes moved by the transcriber
onto the beat still map to the moment the player really played them.

usage: python -m stem2score.feel SONG.json SCORE.musicxml OUT.musicxml [--max-shift 1.0] [--min-gap 0.25]
"""
import argparse
import json
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from music21 import converter

from .grid import load_song


def written_melody(path, grid):
    s = converter.parse(str(path))
    p = s.parts[0]
    out = []
    from music21 import harmony
    for n in p.flatten().notes:
        if isinstance(n, harmony.ChordSymbol) or n.duration.isGrace:  # chord symbols are not melody
            continue
        if n.tie is not None and n.tie.type in ("stop", "continue"):
            continue
        top = max(x.midi for x in n.pitches)
        out.append((float(n.getOffsetInHierarchy(p)), top))
    out.sort()
    # music21 offset 0 = start of the first (pickup) measure = grid beat 0
    return out


def align(W, R, gap=1.2, mism=2.5, band=2.0):
    """W, R: lists of (beat, pitch). Returns list of (i, j) matched pairs."""
    n, m = len(W), len(R)
    INF = 1e18
    cost = {(0, 0): 0.0}
    back = {}
    rowmax = {0: 0}
    # banded DP over (i, j): only j with |R[j].beat - W[i].beat| small enough
    import bisect
    rb = [r[0] for r in R]
    for i in range(n + 1):
        lo = 0 if i == 0 else bisect.bisect_left(rb, W[i - 1][0] - band)
        hi = m if i == 0 else bisect.bisect_right(rb, W[i - 1][0] + band)
        js = range(0, m + 1) if i == 0 else range(lo, hi + 1)
        if i > 0 and (i - 1) in rowmax:  # keep the band connected: skip recorded notes along the previous row
            jj = rowmax[i - 1]
            while jj < hi:
                cost[(i - 1, jj + 1)] = cost[(i - 1, jj)] + gap
                back[(i - 1, jj + 1)] = (i - 1, jj, "r")
                jj += 1
            rowmax[i - 1] = jj
        for j in js:
            if (i, j) == (0, 0):
                continue
            best, arg = INF, None
            if i > 0 and j > 0 and (i - 1, j - 1) in cost:
                d = abs(W[i - 1][0] - R[j - 1][0])
                c = cost[(i - 1, j - 1)] + (d if W[i - 1][1] == R[j - 1][1] else mism + d)
                if c < best:
                    best, arg = c, (i - 1, j - 1, "m")
            if i > 0 and (i - 1, j) in cost and cost[(i - 1, j)] + gap < best:
                best, arg = cost[(i - 1, j)] + gap, (i - 1, j, "w")
            if j > 0 and (i, j - 1) in cost and cost[(i, j - 1)] + gap < best:
                best, arg = cost[(i, j - 1)] + gap, (i, j - 1, "r")
            if arg is not None:
                cost[(i, j)] = best
                back[(i, j)] = arg
                rowmax[i] = max(rowmax.get(i, -1), j)
    # end: best cell with i == n (the band can break across a long rest: then no alignment, no anchors)
    ends = [(c, j) for (i, j), c in cost.items() if i == n]
    if not ends:
        return []
    _, j = min((c + gap * (m - j), j) for c, j in ends)
    i, pairs = n, []
    while (i, j) != (0, 0) and (i, j) in back:
        pi, pj, kind = back[(i, j)]
        if kind == "m" and W[i - 1][1] == R[j - 1][1]:
            pairs.append((i - 1, j - 1))
        i, j = pi, pj
    return pairs[::-1]


def tempo_dir(bpm):
    d = ET.Element("direction")
    ET.SubElement(d, "sound").set("tempo", f"{bpm:.2f}")
    return d


def insert_tempos(src, dst, tempos, grid):
    """tempos: [(score beat from the first measure, bpm)] -> hidden <sound tempo> directions in the XML."""
    tree = ET.parse(src)
    part = tree.getroot().find("part")
    want = {}
    for b, bpm in tempos:
        bar = grid.bar_of_beat(b + 1e-6)
        want.setdefault(bar, []).append((Fraction(b - grid.bar_start_beat(bar)).limit_denominator(96), bpm))
    divisions, placed = None, 0

    def move(tag, beats):
        e = ET.Element(tag)
        ET.SubElement(e, "duration").text = str(int(round(beats * divisions)))
        return e
    for meas in part.findall("measure"):
        n = int(meas.get("number"))
        d = meas.find("attributes/divisions")
        if d is not None:
            divisions = int(d.text)
        if n not in want:
            continue
        pos, todo, items, new = Fraction(0), sorted(want[n]), list(meas), []
        inside = []  # (offset, bpm) inside the voice-1 note just passed: placed after it (and its chord notes)
        end = None

        def flush_inside():
            # cursor at `end`: step back to the mark's moment, place it, step forward again
            nonlocal inside
            for off, bpm in inside:
                back = end - off
                new.extend([move("backup", back), tempo_dir(bpm), move("forward", back)])
            inside = []
        for el in items:
            is_chord_note = el.tag == "note" and el.find("chord") is not None
            if inside and not is_chord_note:
                flush_inside()
            if el.tag == "note" and el.find("grace") is None and el.find("chord") is None:
                if el.findtext("voice", "1") == "1":
                    while todo and todo[0][0] <= pos + Fraction(1, 96):
                        new.append(tempo_dir(todo.pop(0)[1]))
                        placed += 1
                    dur = Fraction(int(el.findtext("duration", "0")), divisions)
                    end = pos + dur
                    while todo and todo[0][0] < end - Fraction(1, 96):  # a tempo change inside a held note
                        inside.append(todo.pop(0))
                        placed += 1
                    pos = end
            elif el.tag == "backup":
                pos -= Fraction(int(el.findtext("duration", "0")), divisions)
            elif el.tag == "forward":
                pos += Fraction(int(el.findtext("duration", "0")), divisions)
            new.append(el)
        if inside:
            flush_inside()
        new += [tempo_dir(bpm) for _, bpm in todo]
        placed += len(todo)
        for el in items:
            meas.remove(el)
        for el in new:
            meas.append(el)
    tree.write(dst, encoding="UTF-8", xml_declaration=True)
    return placed


def tempos_from_points(pts, lo=20.0, hi=400.0):
    """(beat, seconds) points -> [(beat, bpm)] tempo marks. Each segment aims at its target time from where
    the playback really is (a clamped segment arrives late or early; the next one makes up for it, so an
    error never accumulates). Repeated equal marks are left out."""
    tempos, now = [], pts[0][1]
    for (b0, _s0), (b1, s1) in zip(pts, pts[1:]):
        bpm = (b1 - b0) * 60.0 / max(s1 - now, 1e-6)
        bpm = min(hi, max(lo, bpm))
        now += (b1 - b0) * 60.0 / bpm
        if not tempos or abs(tempos[-1][1] - bpm) >= 0.01:
            tempos.append((b0, bpm))
    return tempos


def tempo_points(grid, anchors, min_gap=0.25):
    """(score beat, seconds) points the playback must hit: every measured beat of the grid (so tempo
    changes, also inside a bar, are kept), each nudged by the timing of nearby matched notes. A note's
    residual = its real time - the grid's time for its written beat; between two anchors less than a
    bar apart the residual is interpolated, next to a single anchor it fades out over one bar. An anchor
    that agrees with the grid changes nothing. The score's first beat keeps the grid's time (the
    playback is placed there)."""
    import bisect
    last = grid.bar_start_beat(grid.bars + 1)
    res = {}
    for b, s in anchors:
        res.setdefault(float(b), []).append(float(s) - float(grid.time_of(b)))
    ab = sorted(res)
    ar = [sum(res[b]) / len(res[b]) for b in ab]
    win = float(grid.meter)

    def nudge(b):
        if b <= 0 or not ab:
            return 0.0
        i = bisect.bisect_left(ab, b)
        if i < len(ab) and abs(ab[i] - b) < 1e-9:
            return ar[i]
        lo, hi = i - 1, i
        has_lo = lo >= 0 and b - ab[lo] < win
        has_hi = hi < len(ab) and ab[hi] - b < win
        if has_lo and has_hi:
            w = (b - ab[lo]) / (ab[hi] - ab[lo])
            return ar[lo] + w * (ar[hi] - ar[lo])
        if has_lo:
            return ar[lo] * (1 - (b - ab[lo]) / win)
        if has_hi:
            return ar[hi] * (1 - (ab[hi] - b) / win)
        return 0.0
    cand = [(float(b), float(grid.time_of(b)) + nudge(float(b))) for b in range(0, last + 1)]
    cand += [(b, float(grid.time_of(b)) + r) for b, r in zip(ab, ar) if 0 < b < last and abs(b - round(b)) > 1e-9]
    cand.sort()
    pts = []
    for b, s in cand:
        if pts and (b - pts[-1][0] < min_gap or s <= pts[-1][1]):
            continue
        pts.append((b, s))
    return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("score")
    ap.add_argument("out")
    ap.add_argument("--max-shift", type=float, default=1.0)
    ap.add_argument("--min-gap", type=float, default=0.25)
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    raw = [n for n in json.load(open(Path(cfg["work_dir"]) / "notes.json"))["notes"] if n["kind"] == "mel"]
    R = sorted((grid.beat_of(n["s"]), n["p"], n["s"]) for n in raw)
    W = written_melody(a.score, grid)
    pairs = align(W, [(b, p) for b, p, _ in R])
    shifts = [W[i][0] - R[j][0] for i, j in pairs]
    anchors = [(W[i][0], R[j][2]) for (i, j), sh in zip(pairs, shifts) if abs(sh) < a.max_shift]
    if not anchors:
        print("no written notes could be matched to the recording: tempo marks follow the beat grid only")
    pts = tempo_points(grid, anchors, a.min_gap)
    tempos = tempos_from_points(pts)
    last = 60.0 / grid.beat_len(pts[-1][0])
    if not tempos or abs(tempos[-1][1] - last) >= 0.01:
        tempos.append((pts[-1][0], last))
    placed = insert_tempos(a.score, a.out, tempos, grid)
    big = sum(1 for s in shifts if abs(s) >= 0.4)
    print(f"written melody notes {len(W)}, recorded {len(R)}, aligned pairs {len(pairs)} "
          f"({big} moved by >= 0.4 beat by the transcriber), anchors used {len(pts)}, tempo marks {placed}")
    print("wrote", a.out)


if __name__ == "__main__":
    main()
