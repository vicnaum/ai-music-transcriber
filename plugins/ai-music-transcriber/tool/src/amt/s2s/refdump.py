"""Reference scores (MusicXML/MXL) -> compact text, one line per measure: chord symbols + the top line
(melody) as 'beat:pitch(dur)'. For the AI cleanup pass (reference only).
usage: python -m stem2score.refdump OUT.txt REF.mxl [REF.mxl ...]"""
import sys

from music21 import converter, harmony


def dump(path):
    s = converter.parse(path)
    p = s.parts[0]
    lines = []
    key = s.analyze("key")
    ts = s.flatten().getElementsByClass("TimeSignature")
    from pathlib import Path as _P
    lines.append(f"### {_P(path).name}  (key ~ {key}, time {ts[0].ratioString if ts else '?'}, "
                 f"{len(p.getElementsByClass('Measure'))} measures)")
    for m in p.getElementsByClass("Measure"):
        chords = [c.figure for c in m.recurse().getElementsByClass(harmony.ChordSymbol)]
        notes = []
        for n in m.recurse().notes:
            if isinstance(n, harmony.ChordSymbol):
                continue
            pitch = n.pitches[-1].nameWithOctave  # top note
            beat = float(n.getOffsetInHierarchy(m)) + 1
            g = "g" if n.duration.isGrace else ""
            notes.append(f"{beat:g}:{pitch}{g}({float(n.quarterLength):g})")
        lines.append(f"m{m.number}: [{' '.join(chords)}] {' '.join(notes)}")
    return "\n".join(lines)


if __name__ == "__main__":
    out = []
    for f in sys.argv[2:]:
        try:
            out.append(dump(f))
        except Exception as e:  # noqa
            out.append(f"### {f}: could not read ({e})")
    open(sys.argv[1], "w").write("\n\n".join(out) + "\n")
    print("wrote", sys.argv[1])
