"""Shared helpers for the transcriber kit: the song's clock, its notes and audio, LilyPond MIDI on the song clock."""
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..s2s.grid import load_song

NAMES = "C C# D D# E F F# G G# A A# B".split()


def nm(p):
    return f"{NAMES[int(p) % 12]}{int(p) // 12 - 1}"


def ly_key(key):
    """music21 key name ('C', 'a', 'B-', 'f#', 'E-') -> LilyPond (default Dutch names): 'bes \\major'."""
    key = (key or "c").strip()
    step, acc = key[0].lower(), key[1:].replace("m", "")
    acc = {"": "", "#": "is", "##": "isis", "-": "es", "b": "es", "--": "eses", "bb": "eses"}.get(acc, "")
    tonic = {"ees": "es", "aes": "as", "eeses": "eses", "aeses": "ases"}.get(step + acc, step + acc)
    mode = "\\minor" if key[:1].islower() else "\\major"
    return f"{tonic} {mode}"


def midi_of(name):
    import librosa
    return int(round(librosa.note_to_midi(name.replace("♯", "#").replace("♭", "b"))))


class Song:
    def __init__(self, path):
        if not Path(path).exists():  # a folder name or a title, like every `amt <step>` command accepts
            from ..workflow import song_path
            path = song_path(path)
        self.cfg, self.grid = load_song(path)
        self.dir = Path(self.cfg["_dir"])
        self.work = Path(self.cfg["work_dir"])
        self.stem = self.cfg["stem"]
        self.backing = self.cfg.get("backing")
        g = self.grid
        self.meter, self.pickup, self.bars = g.meter, g.pickup, g.bars
        self.first_bar = 0 if g.pickup else 1

    # --- clock --------------------------------------------------------------------------------
    def t(self, bar, beat=1.0):
        """bar 0.. and beat 1.. -> seconds. Bar 0 (pickup) beats are numbered as the tail of a full bar."""
        g = self.grid
        if bar == 0:
            return g.time_of(beat - 1 - (g.meter - g.pickup))
        return g.time_of(g.bar_start_beat(bar) + beat - 1)

    def bar_beat(self, t):
        g = self.grid
        b = g.beat_of(t)
        bar = g.bar_of_beat(b)
        beat = b - g.bar_start_beat(bar) + (1 if bar else g.meter - g.pickup + 1)
        return bar, beat

    def beat_len(self, bar=1):
        return self.grid.beat_len(self.grid.bar_start_beat(max(bar, 1)))

    # --- data ---------------------------------------------------------------------------------
    @property
    @lru_cache(None)
    def notes(self):
        p = self.work / "notes.json"
        if not p.exists():
            raise SystemExit("no detected notes yet: run `amt draft` first")
        return json.loads(p.read_text(encoding="utf-8"))["notes"]

    def load(self, which="stem", sr=22050, t0=None, t1=None):
        import librosa
        path = self.stem if which == "stem" else self.backing
        off = max(0.0, t0) if t0 is not None else 0.0
        dur = (t1 - off) if t1 is not None else None
        y, _ = librosa.load(path, sr=sr, mono=True, offset=off, duration=dur)
        return y

    def bars_range(self, a=None, b=None):
        a = self.first_bar if a is None else int(a)
        b = self.bars if b is None else int(b)
        return a, b


def score_notes(song: Song, path):
    """A score's notes on the song clock: [(start_s, end_s, midi, kind)].

    Accepts LilyPond (.ly: compiled to MIDI here), MIDI (LilyPond's: time 0 = start of the first
    measure, the pickup if any) or MusicXML. Positions go through the song's beat grid, so a score
    written at a constant tempo lines up with a recording whose tempo moves.
    """
    path = Path(path)
    if path.suffix == ".ly":
        path = compile_ly(path)
    if path.suffix in (".mid", ".midi"):
        import pretty_midi
        pm = pretty_midi.PrettyMIDI(str(path))
        res = pm.resolution
        out = []
        for inst in pm.instruments:
            if inst.is_drum:
                continue
            for n in inst.notes:
                b0 = pm.time_to_tick(n.start) / res
                b1 = pm.time_to_tick(n.end) / res
                out.append((song.grid.time_of(b0), song.grid.time_of(b1), n.pitch, "note"))
        return sorted(out)
    from music21 import converter
    s = converter.parse(str(path))
    out = []
    for p in s.parts:
        for n in p.flatten().notes:
            if n.duration.isGrace:
                continue
            b0 = float(n.getOffsetInHierarchy(p))
            b1 = b0 + float(n.quarterLength)
            for pt in n.pitches:
                out.append((song.grid.time_of(b0), song.grid.time_of(b1), pt.midi, "note"))
    return sorted(out)


def compile_ly(ly: Path):
    """Compile a LilyPond file next to itself (pdf + midi); returns the MIDI path."""
    from .. import engines
    ly = Path(ly)
    try:
        engines.lilypond(ly, ly.parent, formats=("pdf",))
    except RuntimeError as e:
        raise SystemExit(f"LilyPond failed:\n{e}")
    for ext in (".midi", ".mid"):
        m = ly.with_suffix(ext)
        if m.exists():
            return m
    raise SystemExit(f"{ly.name} wrote no MIDI: add a \\midi {{ }} block to its \\score")
