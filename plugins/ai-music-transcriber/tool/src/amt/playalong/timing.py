"""timing.json: when every bar (and optionally every beat) happens in the backing track.

  {"audio": "minus.wav",                      the file the times refer to
   "count_in": [0.07, 1.045, ...],            click times (any number, any spacing), or
               [{"t": 0.07, "label": "1"}, ...]  with the label shown for each click
   "bars": [{"n": 1, "t0": 5.97, "t1": 7.91, "beats": [5.97, 6.45, 6.93, 7.42]}, ...],
                                              played order 1..N; beats = the beat times (optional)
   "meter": 4,                                beats (quarter notes) per bar: 2, 3, 4, 5, 6 (default 4)
   "end": 255.0,                              render end (default: the audio's duration)
   "fade_out": 2.0}                           audio fade at the end in seconds (default 0)
"""


class TimingError(SystemExit):
    pass


class Timing:
    def __init__(self, data, where="timing.json"):
        self.where = where
        self.audio = data.get("audio")
        self.meter = int(data.get("meter", 4))
        bars = data.get("bars") or []
        if not bars:
            raise TimingError(f"{where}: no bars")
        self.bars = []
        for i, b in enumerate(bars, start=1):
            if int(b.get("n", i)) != i:
                raise TimingError(f"{where}: bars must be numbered 1..N in played order (entry {i} has n={b.get('n')})")
            t0, t1 = float(b["t0"]), float(b["t1"])
            if not t1 > t0:
                raise TimingError(f"{where}: bar {i}: t1 {t1} <= t0 {t0}")
            beats = b.get("beats")
            if beats is not None:
                beats = [float(x) for x in beats]
                if len(beats) != self.meter:
                    raise TimingError(f"{where}: bar {i}: 'beats' needs the {self.meter} beat times of a "
                                      f"{self.meter}/4 bar, got {len(beats)}")
                if abs(beats[0] - t0) > 0.002 or any(not y > x for x, y in zip(beats, beats[1:] + [t1])):
                    raise TimingError(f"{where}: bar {i}: beats must start at t0 and rise before t1: {beats} (t0 {t0}, t1 {t1})")
            self.bars.append({"n": i, "t0": t0, "t1": t1, **({"beats": beats} if beats else {})})
        self.gaps = [(a["n"], round(b["t0"] - a["t1"], 4)) for a, b in zip(self.bars, self.bars[1:])
                     if abs(b["t0"] - a["t1"]) > 0.002]
        ci = data.get("count_in") or []
        self.count_in = []
        for k, c in enumerate(ci, start=1):
            if isinstance(c, dict):
                self.count_in.append({"t": float(c["t"]), "label": str(c.get("label", k))})
            else:
                self.count_in.append({"t": float(c), "label": str(k)})
        if any(not y["t"] > x["t"] for x, y in zip(self.count_in, self.count_in[1:])):
            raise TimingError(f"{where}: count_in times must rise")
        if self.count_in and self.count_in[-1]["t"] >= self.bars[0]["t0"]:
            raise TimingError(f"{where}: the count-in must end before bar 1 ({self.bars[0]['t0']} s)")
        self.end = float(data["end"]) if data.get("end") is not None else None
        self.fade_out = float(data.get("fade_out") or 0.0)

    @property
    def n(self):
        return len(self.bars)

    def bar(self, n):
        return self.bars[n - 1]

    def time_at(self, bar, beat):
        """Seconds at a position (bar 1..N, beat in quarter notes from the bar start, 0..meter): along the
        beat times when given, else evenly between t0 and t1."""
        bar = min(max(int(bar), 1), self.n)
        b = self.bars[bar - 1]
        m = self.meter
        beat = min(max(float(beat), 0.0), float(m))
        if "beats" in b:
            pts = b["beats"] + [b["t1"]]
            k = min(int(beat), m - 1)
            return pts[k] + (beat - k) * (pts[k + 1] - pts[k])
        return b["t0"] + beat / float(m) * (b["t1"] - b["t0"])

    def bar_at(self, t):
        """(bar dict, progress 0..1) at time t, or (None, 0.0) outside the bars."""
        for b in self.bars:
            if b["t0"] <= t < b["t1"]:
                return b, (t - b["t0"]) / (b["t1"] - b["t0"])
        return None, 0.0

    def count_in_even(self):
        """A plain count-in: 4 clicks, evenly spaced (+-15 %)."""
        ts = [c["t"] for c in self.count_in]
        if len(ts) != 4:
            return False
        d = [b - a for a, b in zip(ts, ts[1:])]
        return max(d) <= 1.15 * min(d)
