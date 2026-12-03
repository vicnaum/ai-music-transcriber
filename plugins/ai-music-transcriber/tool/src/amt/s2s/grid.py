"""The song's beat grid: seconds <-> beats <-> bars, for constant tempo or a measured beat list.

A grid is a list of beat times (seconds, audio clock) plus where bar 1 starts. Beat index 0 is the
first beat of the song's first notated measure (a pickup measure if there is one).

Config (song JSON, "grid" key), either
  {"bpm": 100, "bar1": 3.020, "meter": 4, "pickup_beats": 1, "bars": 109}
or
  {"beats_file": "beats.txt", "meter": 4, "pickup_beats": 0, "bars": 97}   (one beat time per line,
   the first line = the first beat of measure 1 or of the pickup)
"""
import json
from bisect import bisect_right

import numpy as np


class Grid:
    def __init__(self, beat_times, meter=4, pickup_beats=0, bars=None):
        self.bt = np.asarray(beat_times, float)
        self.meter = meter
        self.pickup = pickup_beats
        self.bars = bars or int((len(self.bt) - pickup_beats) // meter)

    @classmethod
    def from_config(cls, cfg, base_dir="."):
        g = cfg["grid"]
        meter, pickup = g.get("meter", 4), g.get("pickup_beats", 0)
        if "beats_file" in g:
            from pathlib import Path
            bt = [float(x) for x in Path(base_dir, g["beats_file"]).read_text(encoding="utf-8").split()]
            return cls(bt, meter, pickup, g.get("bars"))
        per = 60.0 / g["bpm"]
        bars = g["bars"]
        n = pickup + bars * meter + 8  # a little past the end
        t0 = g["bar1"] - pickup * per
        return cls(t0 + per * np.arange(n), meter, pickup, bars)

    # --- conversions -------------------------------------------------------------
    def beat_of(self, t):
        """seconds -> fractional beat index (extrapolates at both ends)."""
        bt = self.bt
        if t <= bt[0]:
            return (t - bt[0]) / (bt[1] - bt[0])
        if t >= bt[-1]:
            return len(bt) - 1 + (t - bt[-1]) / (bt[-1] - bt[-2])
        i = bisect_right(bt, t) - 1
        return i + (t - bt[i]) / (bt[i + 1] - bt[i])

    def time_of(self, b):
        """fractional beat index -> seconds."""
        bt = self.bt
        i = int(np.floor(b))
        if i < 0:
            return bt[0] + b * (bt[1] - bt[0])
        if i >= len(bt) - 1:
            return bt[-1] + (b - len(bt) + 1) * (bt[-1] - bt[-2])
        return bt[i] + (b - i) * (bt[i + 1] - bt[i])

    def beat_len(self, b):
        i = int(min(max(np.floor(b), 0), len(self.bt) - 2))
        return self.bt[i + 1] - self.bt[i]

    def bar_start_beat(self, bar):
        """bar 1.. -> beat index of its downbeat; bar 0 = the pickup measure."""
        if bar == 0:
            return 0
        return self.pickup + (bar - 1) * self.meter

    def bar_of_beat(self, b):
        if b < self.pickup:
            return 0
        return int((b - self.pickup) // self.meter) + 1

    def bar_time(self, bar):
        return self.time_of(self.bar_start_beat(bar))

    def measure_beats(self, bar):
        return self.pickup if bar == 0 else self.meter


PATH_KEYS = ("stem", "backing", "plus", "work_dir", "out_dir")


def load_config(path):
    """song.json (or its folder) -> config dict with every path made absolute (relative to the folder)."""
    from pathlib import Path
    p = Path(path)
    if p.is_dir():
        p = p / "song.json"
    cfg = json.loads(p.read_text(encoding="utf-8-sig"))
    d = p.resolve().parent
    cfg["_dir"] = str(d)
    cfg["_file"] = str(p.resolve())
    cfg.setdefault("work_dir", "work")
    cfg.setdefault("out_dir", "draft")
    for k in PATH_KEYS:
        if cfg.get(k):
            q = Path(cfg[k])
            cfg[k] = str(q if q.is_absolute() else (d / q).resolve())
    return cfg


def load_song(path):
    cfg = load_config(path)
    if "grid" not in cfg:
        raise SystemExit("this song has no beat grid yet: run `amt grid` first")
    return cfg, Grid.from_config(cfg, cfg["_dir"])
