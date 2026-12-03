"""The score: from the song folder's score.mscz / .mscx / .mxl / .musicxml to the cleaned MusicXML
the engraver uses, plus validation, chord symbols (with their beat offsets) and note events.
"""
import hashlib
import re
import shutil
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction
from pathlib import Path

from . import musescore, styles

SCORE_NAMES = ["score.mscz", "score.mscx", "score.musicxml", "score.mxl", "score.xml"]
# MusicXML <kind> values (MusicXML 4.0); anything else is printed literally by MuseScore
XML_KINDS = {"major", "minor", "augmented", "diminished", "dominant", "major-seventh", "minor-seventh",
             "diminished-seventh", "augmented-seventh", "half-diminished", "major-minor", "major-sixth",
             "minor-sixth", "dominant-ninth", "major-ninth", "minor-ninth", "dominant-11th", "major-11th",
             "minor-11th", "dominant-13th", "major-13th", "minor-13th", "suspended-second",
             "suspended-fourth", "Neapolitan", "Italian", "French", "German", "pedal", "power",
             "Tristan", "other", "none"}

# music21 writes this block; the engraver's geometry assumes its staff space (7 mm / 40 tenths =
# 1.75 mm). MuseScore exports carry their own page layout here, which is replaced by this.
CANONICAL_DEFAULTS = """<defaults>
    <scaling>
      <millimeters>7</millimeters>
      <tenths>40</tenths>
    </scaling>
  </defaults>"""


class ScoreError(SystemExit):
    pass


def sha(data, n=16):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:n]


def find_score(song_dir, name=None):
    if name:
        p = Path(song_dir) / name
        if not p.exists():
            raise ScoreError(f"score {p} (song.json 'score') does not exist")
        return p
    for n in SCORE_NAMES:
        if (Path(song_dir) / n).exists():
            return Path(song_dir) / n
    raise ScoreError(f"no score in {song_dir} (looked for {', '.join(SCORE_NAMES)})")


def acquire(score_path, work, pdf_style=None, pdf_out=None):
    """MusicXML text of the score. .mscz/.mscx are exported by MuseScore (one launch, cached by
    file content in WORK/convert/<hash>/); if pdf_style + pdf_out are given and the score needs that
    launch anyway, the printable PDF is exported in the same launch. .mxl is unzipped.
    Returns (musicxml_text, pdf_path or None)."""
    score_path = Path(score_path)
    ext = score_path.suffix.lower()
    if ext in (".musicxml", ".xml"):
        return score_path.read_text(encoding="utf-8"), None
    if ext == ".mxl":
        with zipfile.ZipFile(score_path) as z:
            names = z.namelist()
            root = None
            if "META-INF/container.xml" in names:
                c = ET.fromstring(z.read("META-INF/container.xml"))
                rf = c.find(".//rootfile")
                root = rf.get("full-path") if rf is not None else None
            root = root or next(n for n in names if n.endswith((".musicxml", ".xml")) and not n.startswith("META-INF"))
            return z.read(root).decode("utf-8"), None
    if ext not in (".mscz", ".mscx"):
        raise ScoreError(f"unsupported score format {score_path.name}")
    data = score_path.read_bytes()
    key = sha(data + (pdf_style or "").encode())
    d = Path(work) / "convert" / key
    xml_out = d / "score.musicxml"
    pdf = d / "score.pdf"
    if not (d / "done").exists():
        d.mkdir(parents=True, exist_ok=True)
        style = None
        outs = [xml_out]
        if pdf_style:
            style = d / "print.mss"
            style.write_text(pdf_style)
            outs.append(pdf)
        musescore.run_job(d, [{"in": score_path.resolve(), "out": outs}], style=style, name="convert")
        (d / "done").write_text("ok\n")
    if pdf_out and pdf.exists():
        Path(pdf_out).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pdf, pdf_out)
    return xml_out.read_text(encoding="utf-8"), (pdf if pdf.exists() else None)


def clean(xml):
    """MusicXML for the video engraving: no colours, tempo/rehearsal marks, page layout or line
    breaks (MuseScore's export carries its layout, breaks and measure widths, and its importer
    honours them); canonical scaling; measures numbered 1..N in played order. A clean music21 score
    passes through unchanged. Returns (text, notes about what was changed)."""
    notes = []

    def sub(pat, rep, s, what, flags=0):
        s2, n = re.subn(pat, rep, s, flags=flags)
        if n:
            notes.append(f"{what}: {n}")
        return s2
    xml = sub(r'\s+color="#[0-9A-Fa-f]{6,8}"', "", xml, "colours removed")
    xml = sub(r"<direction\b(?:(?!</direction>).)*?<(?:metronome|rehearsal)\b.*?</direction>", "", xml,
              "tempo/rehearsal marks removed", re.S)
    xml = sub(r"<print\b[^>]*/>", "", xml, "layout breaks removed")
    xml = sub(r"<print\b[^>]*>.*?</print>", "", xml, "layout breaks removed", re.S)
    xml = sub(r'<supports\b[^>]*element="print"[^>]*/>', "", xml, "layout 'supports' removed")
    m = re.search(r"<defaults>.*?</defaults>", xml, re.S)
    if m and m.group(0) != CANONICAL_DEFAULTS:
        xml = xml[:m.start()] + CANONICAL_DEFAULTS + xml[m.end():]
        notes.append("page layout/scaling replaced by the engraver's")
    elif not m:  # put it where MusicXML wants it: before <credit>/<part-list>
        i = min([j for j in (xml.find("<credit"), xml.find("<part-list")) if j >= 0])
        xml = xml[:i] + CANONICAL_DEFAULTS + "\n  " + xml[i:]
        notes.append("scaling added")
    xml = sub(r'(<measure(?=[\s>])[^>]*?)\s+width="[\d.]+"', r"\1", xml, "measure widths removed")
    # MuseScore 4.7.5 exports a plain major chord it stores without a name (e.g. read from MusicXML
    # <kind>major</kind>, saved as .mscz) as <root>G</root><kind>none</kind>, and its own importer
    # then drops it ("none" = no chord): a root with kind "none" and no text is a major triad
    fixed = [0]

    def none_to_major(mo):
        h = mo.group(0)
        if "<root>" in h and re.search(r'<kind(?:\s+text="")?\s*>none</kind>', h):
            fixed[0] += 1
            return re.sub(r'<kind(?:\s+text="")?\s*>none</kind>', "<kind>major</kind>", h)
        return h
    xml = re.sub(r"<harmony\b.*?</harmony>", none_to_major, xml, flags=re.S)
    if fixed[0]:
        notes.append(f"major chords exported by MuseScore as kind 'none' repaired: {fixed[0]}")
    # MuseScore numbers every 8va/8vb line number="1"; give each line its own number, as music21 writes
    # them (the engraver reads the lines from the XML itself, see engrave.octave_spans)
    counter, open_ = [0], {}
    renumbered = [0]

    def oct_num(mo):
        tag = mo.group(0)
        typ = re.search(r'type="([^"]+)"', tag)
        num = re.search(r'number="([^"]+)"', tag)
        orig = num.group(1) if num else "1"
        if typ and typ.group(1) in ("up", "down"):
            counter[0] += 1
            new = str(counter[0])
            open_[orig] = new
        elif typ and typ.group(1) == "stop":
            new = open_.pop(orig, orig)
        else:
            return tag
        if new == orig and num:
            return tag
        renumbered[0] += 1
        return re.sub(r'number="[^"]+"', f'number="{new}"', tag) if num else tag.replace("<octave-shift", f'<octave-shift number="{new}"', 1)
    xml = re.sub(r"<octave-shift\b[^>]*>", oct_num, xml)
    if renumbered[0]:
        notes.append(f"8va/8vb line numbers made unique: {renumbered[0]}")
    # played-order numbering 1..N (the timing's numbering); MuseScore numbers "implicit" bars apart
    count = [0]

    def renum(mo):
        count[0] += 1
        tag = mo.group(0)
        new = re.sub(r'\snumber="[^"]*"', f' number="{count[0]}"', tag)
        new = new.replace(' implicit="yes"', ' implicit="no"')
        return new
    xml2 = re.sub(r"<measure(?=[\s>])[^>]*>", renum, xml)  # not <measure-style> etc.
    if xml2 != xml:
        notes.append("measures renumbered 1..N")
    return xml2, notes


# ---------------------------------------------------------------- validation (XML level)

def _measures(root):
    parts = root.findall("part")
    return parts[0].findall("measure") if parts else []


def _num(text):
    return Fraction((text or "0").strip())


def _dur(el):
    """Duration (divisions) by which a measure child advances the position."""
    if el.tag == "note":
        return 0 if (el.find("chord") is not None or el.find("grace") is not None) else _num(el.findtext("duration"))
    if el.tag == "forward":
        return _num(el.findtext("duration"))
    if el.tag == "backup":
        return -_num(el.findtext("duration"))
    return 0


def _walk(measure, divisions):
    """Yield (element, position in divisions, divisions) through a measure's children."""
    pos = Fraction(0)
    for el in measure:
        if el.tag == "attributes" and el.find("divisions") is not None:
            divisions = _num(el.findtext("divisions"))
        yield el, pos, divisions
        pos += _dur(el)


def measure_lengths(root):
    """Notated length of every measure in quarter notes (max position any voice reaches)."""
    out, div = [], Fraction(1)
    for m in _measures(root):
        end = Fraction(0)
        for el, pos, div in _walk(m, div):
            if el.tag in ("note", "forward"):
                end = max(end, pos + _dur(el))
        out.append(end / div)
    return out


def validate(xml, n_bars=None, meter=4):
    """(errors, warnings) for a cleaned score. Errors = things the generator can't render right."""
    errors, warnings = [], []
    try:
        root = ET.fromstring(xml.encode("utf-8"))
    except ET.ParseError as e:
        return [f"score is not valid MusicXML: {e}"], []
    if root.tag != "score-partwise":
        return [f"score is <{root.tag}>; export it as partwise MusicXML (MuseScore does)"], []
    parts = root.findall("part-list/score-part")
    if len(parts) != 1:
        names = [p.findtext("part-name") or p.get("id") for p in parts]
        errors.append(f"score has {len(parts)} parts ({', '.join(names)}); the generator needs exactly one part "
                      f"with one staff - remove the others and re-export")
    staves = {int(s.text) for s in root.iter("staves") if (s.text or "").strip().isdigit()}
    if staves and max(staves) > 1:
        errors.append(f"the part has {max(staves)} staves; the generator needs one staff (for now)")
    ms = _measures(root)
    bad_time = []
    for i, m in enumerate(ms, start=1):
        for t in m.iter("time"):
            if t.find("senza-misura") is not None or (t.findtext("beats"), t.findtext("beat-type")) != (str(meter), "4"):
                bad_time.append(f"bar {i}: {t.findtext('beats')}/{t.findtext('beat-type')}")
    if bad_time:
        errors.append(f"the timing says {meter}/4; the score must be in constant {meter}/4: " + "; ".join(bad_time[:6]))
    if ms and not any(True for _ in ms[0].iter("time")):
        warnings.append("bar 1 has no time signature (MuseScore assumes 4/4)")
    jumps = []
    for i, m in enumerate(ms, start=1):
        for bl in m.iter("barline"):
            if bl.find("repeat") is not None:
                jumps.append(f"bar {i}: repeat barline")
            if bl.find("ending") is not None:
                jumps.append(f"bar {i}: volta")
        for tag in ("segno", "coda"):
            if any(True for _ in m.iter(tag)):
                jumps.append(f"bar {i}: {tag}")
        for snd in m.iter("sound"):
            for a in ("dacapo", "dalsegno", "tocoda", "fine", "segno", "coda", "forward-repeat"):
                if snd.get(a) is not None:
                    jumps.append(f"bar {i}: jump ({a})")
        for w in m.iter("words"):
            if re.search(r"\b(D\.\s?C\.|D\.\s?S\.|Fine|To Coda|al Coda)\b", w.text or ""):
                jumps.append(f"bar {i}: '{w.text.strip()}'")
        if any(True for _ in m.iter("measure-repeat")):
            jumps.append(f"bar {i}: bar-repeat sign")
    if jumps:
        errors.append("the score must be written out in played order (no repeats, voltas, jumps or bar-repeat "
                      "signs): " + "; ".join(sorted(set(jumps), key=jumps.index)[:8]))
    lens = measure_lengths(root)
    short = [f"bar {i}: {float(q):g} beats" for i, q in enumerate(lens, start=1) if q != meter]
    if short:
        errors.append(f"every bar must hold exactly {meter} quarter notes (write a pickup as a full bar with rests): "
                      + "; ".join(short[:8]) + (f" (+{len(short) - 8} more)" if len(short) > 8 else ""))
    if n_bars is not None and len(ms) != n_bars:
        errors.append(f"the score has {len(ms)} bars but timing.json has {n_bars} (played order, 1..N, must match)")
    harms = list(root.iter("harmony"))
    if not harms:
        warnings.append("the score has no chord symbols (the chord grid stays empty unless song.json gives chords)")
    for h in harms:
        k = h.findtext("kind")
        if k is not None and k.strip() not in XML_KINDS:
            warnings.append(f"chord kind {k.strip()!r} is not a MusicXML kind - MuseScore prints it literally "
                            f"(music21's 'A7sus4' figure does this; write kind suspended-fourth + degree 7)")
    return errors, warnings


# ---------------------------------------------------------------- chord symbols

def harmonies(xml):
    """Chord symbols in score order: [{bar, beat (quarters from the bar start, Fraction), root:
    (step, alter) or None, kind, text, degrees [(value, alter, type)], bass: (step, alter) or None}]."""
    root = ET.fromstring(xml.encode("utf-8"))
    out, div = [], Fraction(1)
    for i, m in enumerate(_measures(root), start=1):
        for el, pos, div in _walk(m, div):
            if el.tag != "harmony":
                continue
            off = _num(el.findtext("offset"))
            r = el.find("root")
            b = el.find("bass")
            k = el.find("kind")
            out.append({
                "bar": i, "beat": (pos + off) / div,
                "root": (r.findtext("root-step").strip(), int(float(r.findtext("root-alter") or 0))) if r is not None else None,
                "kind": (k.text or "").strip() if k is not None else "",
                "text": k.get("text") if k is not None else None,
                "degrees": [(int(float(d.findtext("degree-value") or 0)), int(float(d.findtext("degree-alter") or 0)),
                             (d.findtext("degree-type") or "").strip()) for d in el.findall("degree")],
                "bass": (b.findtext("bass-step").strip(), int(float(b.findtext("bass-alter") or 0))) if b is not None else None,
            })
    return out


# ---------------------------------------------------------------- note events (for the synthesized part)

def events(xml_path):
    """Note events (bar, beat, dur, sounding midi list, tie, grace) as scripts/score2events.py made
    them. MusicXML <pitch> is the sounding pitch; 8vb lines only move the display."""
    from music21 import chord, converter, harmony, note
    s = converter.parse(str(xml_path))
    part = s.parts[0]
    out = []
    for idx, m in enumerate(part.getElementsByClass("Measure"), start=1):
        for el in m.recurse().notesAndRests:
            if isinstance(el, harmony.Harmony):
                continue
            dur = 0.0 if el.duration.isGrace else float(el.quarterLength)
            beat = float(el.getOffsetInHierarchy(m))
            if isinstance(el, note.Rest):
                out.append({"bar": idx, "beat": beat, "dur": dur, "midi": None, "tie": False, "grace": False})
                continue
            ns = list(el.notes) if isinstance(el, chord.Chord) else [el]
            midi = sorted({n.pitch.midi for n in ns})
            tied = any(n.tie is not None and n.tie.type in ("start", "continue") for n in ns) or \
                (el.tie is not None and el.tie.type in ("start", "continue"))
            out.append({"bar": idx, "beat": beat, "dur": dur, "midi": midi, "tie": tied, "grace": el.duration.isGrace})
    out.sort(key=lambda e: (e["bar"], e["beat"], not e["grace"]))
    return out


def print_style_text(spelling):
    return styles.print_style(spelling)
