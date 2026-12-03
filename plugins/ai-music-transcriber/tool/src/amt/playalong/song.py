"""Song folder loader (format playalong-song/0.2; reads 0.1 folders too).

A song folder holds song.json, timing.json, the score (score.mscz or score.musicxml), the minus
audio and optionally the plus audio. See README.md ("Song folder format") for the fields.
"""
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import chords, config
from .timing import Timing

FORMATS = ("playalong-song/0.1", "playalong-song/0.2")

VIDEO_DEFAULTS = {
    "size": [1920, 1080],        # tablet: 1920x1200 needs H.264 Level 5.0, which its player refuses
    "fps": 30,
    "layout": "lines",           # screen-wide lines of score
    "line_change": "halfpage",   # half-page turns (the player's pick)
    "header": "compact",         # song progress on top, 8-bar chord grid, big chord -> next
    "staff_space_px": 20,
    "view_width_px": 1880,       # width of a line of score
    "band_spaces": 17,
    "line_gap_spaces": 4.5,      # system gap in the layout pass
    "lines_y": 206,              # music area: top ...
    "lines_h": 868,              # ... and height (fits 3 lines + a peek at 1080)
    "count_in_dots": "auto",     # a row of dots per click: auto = unless a plain 4-click count-in
    "crf": 18,
    "audio_bitrate": "192k",
}
PLUS_DEFAULTS = {"part_db": 10.0, "program": 21, "velocity": 96, "fluidsynth_gain": 0.7}


class SongError(SystemExit):
    pass


def audio_duration(path):
    r = subprocess.run([config.ffprobe(), "-v", "error", "-show_entries", "format=duration", "-of",
                        "default=nw=1:nk=1", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        raise SongError(f"can't read the duration of {path}: {r.stderr.strip()[-300:]}")


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


@dataclass
class Song:
    dir: Path
    format: str
    title: str
    artist: str
    instrument: str
    key: str
    slug: str
    score_name: str
    minus: Path
    plus: Path
    timing: Timing
    sections: list
    overrides: dict           # bar -> [(beat quarters, symbol or None)] (header only)
    spelling: str
    video: dict
    plus_cfg: dict
    warnings: list = field(default_factory=list)

    @property
    def end(self):
        return self.timing.end if self.timing.end is not None else audio_duration(self.minus)


def _spelling(v):
    v = (v or "german").lower()
    if v.startswith("german"):
        return "german_pure" if ("pure" in v or "full" in v) else "german"
    if v.startswith("standard") or v.startswith("english"):
        return "standard"
    raise SongError(f"song.json: chord_spelling {v!r}: use 'german' (H = B natural), 'german_pure' or 'standard'")


def _overrides(raw, where):
    """song.json "chords": {"12": "Dm", "13": {"1": "Dm", "3": "Dm7+"}, "14": null} -> per bar
    [(beat in quarters from the bar start, symbol or None)]."""
    out = {}
    for k, v in (raw or {}).items():
        if not str(k).isdigit():
            continue
        bar = int(k)
        if isinstance(v, dict):
            items = []
            for beat, sym in v.items():
                b = float(beat)
                if not 1 <= b < 5:
                    raise SongError(f"{where}: chords[{k}]: beat {beat} (beats are 1-4)")
                items.append((b - 1, sym))
            out[bar] = sorted(items)
        elif isinstance(v, list):  # the prep tools' form: [[offset in quarters 0..3.x, chord], ...]
            if any(not (isinstance(p, list) and len(p) == 2 and 0 <= float(p[0]) < 4) for p in v):
                raise SongError(f"{where}: chords[{k}]: a list must hold [offset 0-4, chord] pairs, got {v}")
            out[bar] = sorted((float(o), sym) for o, sym in v)
        else:
            out[bar] = [(0.0, v)]
        for _, sym in out[bar]:
            if sym is not None:
                try:
                    chords.parse_symbol(sym)
                except ValueError as e:
                    raise SongError(f"{where}: chords[{k}]: {e}")
    return out


def load(song_dir):
    d = Path(song_dir)
    sj = d / "song.json"
    if not sj.exists():
        raise SongError(f"{d}: no song.json")
    s = json.loads(sj.read_text(encoding="utf-8"))
    fmt = s.get("format", "playalong-song/0.2")
    if fmt not in FORMATS:
        raise SongError(f"song.json: unknown format {fmt!r} (this generator reads {', '.join(FORMATS)})")
    warnings = []
    tj = d / "timing.json"
    if not tj.exists():
        raise SongError(f"{d}: no timing.json")
    tdata = json.loads(tj.read_text(encoding="utf-8"))
    if not tdata.get("count_in") and s.get("count_in"):  # 0.1 kept it in song.json too
        tdata["count_in"] = s["count_in"]
    timing = Timing(tdata, str(tj))
    if timing.gaps:
        warnings.append(f"timing.json: bars not back to back (bar, gap s): {timing.gaps[:5]}")
    if not timing.count_in:
        warnings.append("timing.json: no count_in - the video starts without a count-in display")

    audio = s.get("audio") or {}
    minus = d / (audio.get("minus") or timing.audio or "minus.mp3")
    if not minus.exists():
        raise SongError(f"{d}: minus audio {minus.name} not found")
    if timing.audio and Path(timing.audio).name != minus.name:
        warnings.append(f"timing.json refers to {timing.audio} but the minus audio is {minus.name}: "
                        f"they must be the same recording (same clock)")
    plus = d / audio["plus"] if audio.get("plus") else None
    if plus is not None and not plus.exists():
        raise SongError(f"{d}: plus audio {plus.name} (song.json) not found")

    n = timing.n
    sections = s.get("sections") or [{"name": "", "first": 1, "last": n}]
    # also the prep tools' form ["A", 1, 12]
    sections = [dict(zip(("name", "first", "last"), sec)) if isinstance(sec, (list, tuple)) else sec for sec in sections]
    expect = 1
    for i, sec in enumerate(sections):
        if not {"name", "first", "last"} <= set(sec):
            raise SongError(f"song.json: section {i + 1} needs name, first, last")
        if sec["first"] != expect or sec["last"] < sec["first"]:
            raise SongError(f"song.json: sections must cover bars 1..{n} in order without gaps "
                            f"(section {i + 1} '{sec['name']}' is {sec['first']}-{sec['last']}, expected to start at {expect})")
        for sym in sec.get("grid") or []:
            if sym is not None:
                try:
                    chords.parse_symbol(sym)
                except ValueError as e:
                    raise SongError(f"song.json: section {i + 1} grid: {e}")
        expect = sec["last"] + 1
    if expect - 1 != n:
        raise SongError(f"song.json: sections end at bar {expect - 1} but timing.json has {n} bars")

    video = dict(VIDEO_DEFAULTS)
    if fmt.endswith("0.1"):  # 0.1 "video_defaults" is mostly prose: take the few machine values
        vd = s.get("video_defaults") or {}
        if isinstance(vd.get("size"), list):
            video["size"] = vd["size"]
        for k in ("staff_space_px", "line_gap_spaces"):
            if isinstance(vd.get(k), (int, float)):
                video[k] = vd[k]
        if vd.get("page_change") in ("halfpage",):
            video["line_change"] = vd["page_change"]
    else:
        for k, v in (s.get("video") or {}).items():
            if k not in VIDEO_DEFAULTS:
                raise SongError(f"song.json: unknown video setting {k!r} (known: {', '.join(VIDEO_DEFAULTS)})")
            video[k] = v
    if video["layout"] != "lines" or video["line_change"] != "halfpage" or video["header"] != "compact":
        raise SongError("song.json: only layout 'lines' with line_change 'halfpage' and header 'compact' "
                        "are implemented")
    plus_cfg = dict(PLUS_DEFAULTS)
    plus_cfg.update(s.get("plus") or {})

    title = s.get("title") or d.name
    instrument = s.get("instrument") or "accordion"
    return Song(dir=d, format=fmt, title=title, artist=s.get("artist", ""), instrument=instrument,
                key=s.get("key", ""), slug=s.get("slug") or slugify(d.name), score_name=s.get("score"),
                minus=minus, plus=plus, timing=timing, sections=sections,
                overrides=_overrides(s.get("chords"), "song.json"), spelling=_spelling(s.get("chord_spelling")),
                video=video, plus_cfg=plus_cfg, warnings=warnings)
