"""Score text <-> MusicXML (music21). The score text is the editable source of truth:

  m<N>: TOKEN ...        voice 1 of measure N (m0 = pickup measure, if the song has one)
  m<N>v2: TOKEN ...      voice 2 (optional)
  TOKEN = DUR ':' WHAT FLAGS
    DUR  = w h q 8 16 32, optional '.' (dotted), optional 't' (triplet member: 8t = 1/3 beat,
           16t = 1/6 beat = sextuplet 16th, qt = 2/3 beat) | g (grace note, no duration)
    WHAT = r (rest) | A4 | A4+C5 (chord); sharps '#', flats 'b'
    FLAGS: '~' tie into the next event (pitches it shares), '!' doubtful (red in review mode)
Each voice line must add up to the measure's beats (checked).

usage: python -m stem2score.notation SONG.json SCORE.txt OUT.musicxml [--review] [--bars A-B]
"""
import argparse
import re
from fractions import Fraction

from music21 import chord, clef, harmony, instrument, key, metadata, meter, note, stream, tempo, tie

BASE = {"w": Fraction(4), "h": Fraction(2), "q": Fraction(1), "8": Fraction(1, 2), "16": Fraction(1, 4),
        "32": Fraction(1, 8), "g": Fraction(0)}
TOK = re.compile(r"^(w|h|q|8|16|32|g)(\.?)(t?):(r|[A-G](?:#|b)?\d(?:\+[A-G](?:#|b)?\d)*)([~!]*)$")
RED = "#d00000"
INSTRUMENTS = {"accordion": instrument.Accordion, "piano": instrument.Piano, "guitar": instrument.AcousticGuitar,
               "violin": instrument.Violin, "flute": instrument.Flute, "voice": instrument.Vocalist}


def parse(path, measure_beats):
    out = {}
    for raw in open(path, encoding="utf-8"):
        line = raw.split("%", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        head, body = line.split(":", 1)
        mm = re.match(r"^m(\d+)(v2)?$", head.strip())
        n, v = int(mm.group(1)), (2 if mm.group(2) else 1)
        evs = []
        for tok in body.split():
            m = TOK.match(tok)
            if not m:
                raise SystemExit(f"m{n}: bad token {tok!r}")
            d, dot, trip, what, flags = m.groups()
            dur = BASE[d] * (Fraction(3, 2) if dot else 1) * (Fraction(2, 3) if trip else 1)
            evs.append(dict(dur=dur, grace=d == "g", pitches=None if what == "r" else what.split("+"),
                            tie="~" in flags, check="!" in flags))
        total = sum(e["dur"] for e in evs)
        if total != measure_beats(n):
            raise SystemExit(f"m{n} v{v}: {total} beats, want {measure_beats(n)}")
        out.setdefault(n, {})[v] = evs
    return out


def m21p(s):
    return s[0] + s[1:].replace("b", "-")


def make_el(e, review):
    ql = e["dur"]
    ql = float(ql) if ql.denominator in (1, 2, 4, 8) else ql
    if e["pitches"] is None:
        el = note.Rest(quarterLength=ql)
    elif len(e["pitches"]) == 1:
        el = note.Note(m21p(e["pitches"][0]), quarterLength=ql)
    else:
        el = chord.Chord([m21p(p) for p in e["pitches"]], quarterLength=ql)
    if review and e["check"] and e["pitches"]:
        el.style.color = RED
    if e["grace"]:
        el = el.getGrace()
    return el


def chord_figure(c):
    """chord-detector labels (CM7, Bm7-5, E7(b9), Dm7(9), Bb, F/Bb) -> lead-sheet figures music21 understands
    (flats of the root and of the bass are written '-' for music21: Bb -> B-, F/Bb -> F/B-)."""
    import re as _re
    c = _re.sub(r"^([A-G])b", r"\1-", c)
    c = _re.sub(r"/([A-G])b", r"/\1-", c)
    c = c.replace("M7(9)", "maj9").replace("M7", "maj7").replace("m7-5", "m7b5").replace("7(9,b13)", "9")
    c = c.replace("m7(9)", "m9").replace("7(9)", "9").replace("7(b9)", "7b9")
    return c


def safe_chord(fig):
    """a ChordSymbol; when music21 doesn't know an extension, fall back to the plainer chord."""
    import re
    main, _, bass = fig.partition("/")
    plain = re.sub(r"\([^)]*\)", "", main) + (f"/{bass}" if bass else "")  # without the bracketed tensions
    for f in (fig, fig.replace("maj9", "maj7"), re.sub(r"(m?)9", r"\g<1>7", fig), re.sub(r"7b9", "7", fig),
              re.sub(r"(maj7|m7b5|m7|7|m9|9|maj9|7b9)", lambda x: {"m9": "m7", "9": "7", "maj9": "maj7", "7b9": "7"}.get(x.group(1), x.group(1)), fig),
              plain, re.sub(r"\([^)]*\)", "", main)):
        try:
            return harmony.ChordSymbol(f)
        except Exception:  # noqa
            continue
    # the bare triad; "m" only as minor, never the "m" of "maj"
    return harmony.ChordSymbol(re.match(r"[A-G][#b-]?(?:m(?!aj))?", fig).group(0))


def build(meas, cfg, grid, review=False, bars=None, title=None, chords=None):
    s = stream.Score()
    s.insert(0, metadata.Metadata(title=title or cfg.get("title", ""), composer=cfg.get("composer", "")))
    p = stream.Part()
    inst = cfg.get("instrument", {})
    cls = INSTRUMENTS.get(inst.get("name", "").replace("bayan", "accordion"))
    if cls is not None:
        ins = cls()
    else:
        try:
            ins = instrument.instrumentFromMidiProgram(int(inst.get("gm_program", 0)))
        except Exception:  # noqa: BLE001
            ins = instrument.Piano()
    # the score is written at concert pitch (as it sounds): no transposing-instrument <transpose>
    # (an alto sax would otherwise play everything a sixth lower), and the song's own GM sound
    ins.transposition = None
    if inst.get("gm_program") is not None:
        ins.midiProgram = int(inst["gm_program"])
    p.insert(0, ins)
    p.partName = ""
    chains = {1: [], 2: []}
    first = True
    for n in sorted(meas):
        if bars and not (bars[0] <= n <= bars[1]):
            continue
        m = stream.Measure(number=n)
        if first:
            m.insert(0, clef.TrebleClef())
            m.insert(0, key.Key(cfg.get("key", "C")))
            m.insert(0, meter.TimeSignature(f"{grid.meter}/4"))
            bpm = cfg["grid"].get("bpm")
            if bpm:
                m.insert(0, tempo.MetronomeMark(number=bpm))
            first = False
        if n == 0 and grid.pickup:
            m.paddingLeft = float(grid.meter - grid.pickup)
        voices = meas[n]
        if 2 in voices:
            for v in (1, 2):
                vo = stream.Voice(id=str(v))
                for e in voices[v]:
                    el = make_el(e, review)
                    vo.append(el)
                    if e["pitches"] and not e["grace"]:
                        chains[v].append((el, e))
                m.insert(0, vo)
        else:
            for e in voices[1]:
                el = make_el(e, review)
                m.append(el)
                if e["pitches"] and not e["grace"]:
                    chains[1].append((el, e))
        for k, c in enumerate((chords or {}).get(str(n), [])):  # after the notes: append() goes after them
            if c and c != "N":
                cs = safe_chord(chord_figure(c))
                cs.duration.quarterLength = 0
                m.insert(float(k * grid.meter / len((chords or {}).get(str(n), [1]))), cs)
        p.append(m)

    def notes_of(el):
        return list(el.notes) if isinstance(el, chord.Chord) else [el]
    for v in (1, 2):
        ch = chains[v]
        for (a, ea), (b, eb) in zip(ch, ch[1:]):
            if not ea["tie"]:
                continue
            for na in notes_of(a):
                for nb in notes_of(b):
                    if na.pitch.midi == nb.pitch.midi:
                        na.tie = tie.Tie("continue" if na.tie is not None and na.tie.type == "stop" else "start")
                        nb.tie = tie.Tie("stop")
    s.append(p)
    return s


def txt_to_musicxml(txt, out, cfg, grid, review=False, bars=None, title=None, chords=None):
    meas = parse(txt, grid.measure_beats)
    build(meas, cfg, grid, review, bars, title, chords).write("musicxml", fp=str(out))
    if grid.pickup:  # mark the pickup as an incomplete measure, so MuseScore numbers bars like we do
        x = open(out, encoding="utf-8").read()
        x = x.replace('<measure implicit="no" number="0">', '<measure implicit="yes" number="0">', 1)
        x = x.replace('<measure number="0">', '<measure implicit="yes" number="0">', 1)
        open(out, "w", encoding="utf-8").write(x)
    return out


def main():
    from .grid import load_song
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("txt")
    ap.add_argument("out")
    ap.add_argument("--review", action="store_true")
    ap.add_argument("--bars", default=None)
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    bars = tuple(map(int, a.bars.split("-"))) if a.bars else None
    txt_to_musicxml(a.txt, a.out, cfg, grid, a.review, bars)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
