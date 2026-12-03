"""Chord symbols for the video header, spelled exactly as MuseScore engraves them.

MuseScore prints a chord symbol as  root + extension + "/" + bass  (Harmony::harmonyName, MuseScore
4.7.5): root and bass come from tpc2name() with the score's chordSymbolSpelling, the extension is the
chord's stored name ("m7", "maj7", "m7b5", "mmaj7", "sus4b7", ...), and accidental tokens are drawn
as symbols. What chordSymbolSpelling does (verified by engraving a test score, MuseScore 4.7.5):
  standard     B natural "B",  B-flat "B♭"
  german       B natural "H",  B-flat "B♭"   (only B natural changes; also in slash basses: "G/H")
  german_pure  B natural "H",  B-flat "B",   other accidentals as German suffixes ("Es", "Fis")
The stored names are read back from MuseScore itself (an .mscz export of the cleaned score) so the
header shows exactly the engraved text; `fallback_name` covers scores MuseScore didn't see.
"""
import re
import zipfile
import xml.etree.ElementTree as ET

STEP_TPC = {"F": 13, "C": 14, "G": 15, "D": 16, "A": 17, "E": 18, "B": 19}
ACC_SYM = {-3: "♭𝄫", -2: "𝄫", -1: "♭", 0: "", 1: "♯", 2: "𝄪", 3: "♯𝄪"}
PURE_FLAT = {1: "es", 2: "eses", 3: "eseses"}


def to_tpc(step, alter=0):
    return STEP_TPC[step.upper()] + 7 * int(alter)


def tpc_step_alter(tpc):
    return "FCGDAEB"[(tpc + 1) % 7], (tpc + 1) // 7 - 2


def spell(tpc, spelling="german"):
    """Root/bass name as MuseScore prints it (pitchspelling.cpp tpc2name + the accidental symbols)."""
    step, alter = tpc_step_alter(tpc)
    if spelling not in ("german", "german_pure"):
        return step + ACC_SYM[alter]
    s = "H" if step == "B" else step
    if s == "H" and alter == -1:
        s = "B"
        if spelling == "german_pure":
            return s
    if spelling == "german_pure":
        if alter < 0:
            return s + ("s" if alter == -1 and step in "AE" else PURE_FLAT[-alter])
        return s + "is" * alter
    return s + ACC_SYM[alter]


_QUALITY = [("o", "°"), ("0", "ø"), ("^", "△"), ("t", "△")]


def render_ext(name):
    """A stored extension name as drawn by MuseScore's standard chord style (chords_std.xml tokens):
    b/#/bb/## before a degree -> ♭ ♯ 𝄫 𝄪, a leading o -> °, 0 -> ø, ^/t -> △, 69 -> 6/9."""
    e = (name or "").replace("=", "")
    for q, sym in _QUALITY:
        if e.startswith(q) and not e.startswith("omit"):
            e = sym + e[len(q):]
            break
    e = e.replace("69", "6/9") if re.fullmatch(r"m?69", e) else e
    e = re.sub(r"bb(?=\d)", "𝄫", e)
    e = re.sub(r"##(?=\d)", "𝄪", e)
    e = re.sub(r"b(?=\d)", "♭", e)
    e = re.sub(r"#(?=\d)", "♯", e)
    return e


def display(root_tpc, name, bass_tpc=None, spelling="german"):
    if root_tpc is None:
        return render_ext(name) or "N.C."
    s = spell(root_tpc, spelling) + render_ext(name)
    if bass_tpc is not None:
        s += "/" + spell(bass_tpc, spelling)
    return s


# names MuseScore 4.7.5 stores for MusicXML kinds without a usable text attribute (observed by
# engraving test scores; used only when MuseScore's own reading isn't available)
_KIND_NAME = {"major": "", "minor": "m", "augmented": "aug", "diminished": "dim", "dominant": "7",
              "major-seventh": "maj7", "minor-seventh": "m7", "diminished-seventh": "dim7",
              "augmented-seventh": "aug7", "half-diminished": "m7b5", "major-minor": "mmaj7",
              "major-sixth": "6", "minor-sixth": "m6", "dominant-ninth": "9", "major-ninth": "maj9",
              "minor-ninth": "m9", "dominant-11th": "11", "minor-11th": "m11", "dominant-13th": "13",
              "minor-13th": "m13", "suspended-second": "sus2", "suspended-fourth": "sus4", "power": "5"}


def fallback_name(h):
    """Best guess of MuseScore's stored name for a <harmony> it hasn't read itself."""
    if h["kind"] == "none":
        return h.get("text") or "N.C."
    if h.get("text"):
        return h["text"]
    base = _KIND_NAME.get(h["kind"], h["kind"])
    for v, a, t in h.get("degrees", []):
        acc = {-1: "b", 1: "#"}.get(a, "")
        base += f"{'add' if t == 'add' and v in (2, 4, 9, 11, 13) and a == 0 else ''}{acc}{v}"
    return base


def fallback_display(h, spelling="german"):
    """Best guess of the printed text of a <harmony> (score.harmonies entry) MuseScore hasn't read:
    kind "none" prints just its text (MuseScore drops the root)."""
    root = to_tpc(*h["root"]) if h["root"] and h["kind"] != "none" else None
    bass = to_tpc(*h["bass"]) if h["bass"] and h["kind"] != "none" else None
    return display(root, fallback_name(h), bass, spelling)


def mscz_harmonies(mscz):
    """MuseScore's own reading of every chord symbol, per measure in order:
    [[(root_tpc or None, stored name, bass_tpc or None), ...] per measure] (first staff)."""
    with zipfile.ZipFile(mscz) as z:
        name = next(n for n in z.namelist() if n.endswith(".mscx"))
        root = ET.fromstring(z.read(name))
    staff = root.find("Score/Staff")
    out = []
    for m in staff.findall("Measure"):
        hs = []
        for h in m.iter("Harmony"):
            info = h.find("harmonyInfo")
            src = info if info is not None else h  # MuseScore < 4.5 stores them directly
            r = src.findtext("root")
            b = src.findtext("bass") if src.find("bass") is not None else src.findtext("base")  # 4.7: <bass>, older: <base>
            hs.append((int(r) if r not in (None, "") else None, src.findtext("name") or "",
                       int(b) if b not in (None, "") else None))
        out.append(hs)
    return out


def parse_symbol(s):
    """A chord written in song.json (standard English spelling: 'Bb', 'F#m7', 'Bm' = B minor, 'H' also
    accepted for B natural, 'Dm7+', 'F/Bb', 'N.C.') -> (root_tpc or None, extension, bass_tpc or None)."""
    s = s.strip()
    if s.upper() in ("N.C.", "NC", "N.C"):
        return None, "N.C.", None
    m = re.fullmatch(r"([A-H])(bb|##|b|#|♭|♯)?(.*?)(?:/([A-H])(bb|##|b|#|♭|♯)?)?", s)
    if not m:
        raise ValueError(f"can't read chord {s!r}")
    acc = {"b": -1, "♭": -1, "bb": -2, "#": 1, "♯": 1, "##": 2, None: 0}

    def tp(step, a):
        return to_tpc("B" if step == "H" else step, acc[a])
    return tp(m.group(1), m.group(2)), m.group(3), (tp(m.group(4), m.group(5)) if m.group(4) else None)


class ChordTrack:
    """Chord changes on the timeline. events: [{bar, beat, name}] (beat in quarters from the bar
    start, name = display text). A bar without a chord symbol keeps the chord that is sounding."""

    def __init__(self, events, timing):
        self.events = sorted(events, key=lambda e: (e["bar"], e["beat"]))
        for e in self.events:
            e["t"] = timing.time_at(e["bar"], float(e["beat"]))
        self.by_bar = {}
        for e in self.events:
            self.by_bar.setdefault(e["bar"], []).append(e)

    def index_at(self, t):
        i = -1
        for k, e in enumerate(self.events):
            if e["t"] <= t + 1e-9:
                i = k
            else:
                break
        return i

    def current(self, t):
        i = self.index_at(t)
        return self.events[i]["name"] if i >= 0 else None

    def next_after(self, t, bar_n, look_bars=3):
        """The next chord change after the current one, if it comes within the next look_bars bars."""
        i = self.index_at(t)
        for e in self.events[i + 1:]:
            if e["t"] > t + 1e-9:
                return e["name"] if e["bar"] <= bar_n + look_bars else None
        return None

    def cells(self, bar):
        """[(beat, name)] of a bar for the grid."""
        return [(float(e["beat"]), e["name"]) for e in self.by_bar.get(bar, [])]
