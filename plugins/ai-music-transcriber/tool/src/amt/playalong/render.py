"""Frame renderer + encoder (port of scripts/render_video.py: the decided layout only).

Layout "lines" with half-page turns: compact header (song progress pinned to the top, chord grid 8
bars wide, the current chord big with "-> next"), below it the engraved lines; the bar being played
is lit light yellow, an orange marker sits at the current line. Pages hold whole lines without
overlap; on the last line of a page an orange line fades in above it and the lines above already
show the next page; when the next page starts the bottom switches too.

Additions over the original renderer (each only takes effect where that renderer had no answer,
so its frames stay pixel-identical): several chords in a bar (split grid cell; the big chord changes
on its beat), chord names too wide for their space (smaller type), glyphs the fonts lack (♭ from the
symbols font), sections longer than 3 grid rows (a window of rows that follows the playhead), any
count-in (labels per click; a row of dots when it isn't 4 even clicks).
"""
import math
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from . import config

YEL_TINT, YEL_FILL = (255, 248, 214), (255, 232, 128)
RED = (143, 42, 34)
RED_LIGHT = (176, 96, 90)
ORANGE = (240, 138, 36)
GREY = (150, 150, 150)
GREY_LIGHT = (205, 205, 205)
TEXT = (60, 60, 60)
HILITE = np.array([255, 238, 140], np.float32) / 255  # multiply colour for the bar highlight
SEP = (240, 160, 30)  # the "page turning here" line of the half-page turn
MIN_GAP = 18


@lru_cache(None)
def font(name, size):
    return ImageFont.truetype(config.font(name), size)


@lru_cache(None)
def _cmap(name):
    return set(TTFont(config.font(name), fontNumber=0).getBestCmap())


def _runs(text, name):
    """Split text into (run, font name) so glyphs the font lacks come from the symbols font."""
    have = _cmap(name)
    out = []
    for ch in text:
        fn = name if (ord(ch) in have or ch == " ") else "symbols"
        if out and out[-1][1] == fn:
            out[-1][0] += ch
        else:
            out.append([ch, fn])
    return out


def _sym_stroke(size, name):
    return max(1, round(size / 36)) if name in ("sans_bold", "serif_bold") else 0


def text_width(d, text, name, size):
    w = 0.0
    for run, fn in _runs(text, name):
        w += d.textlength(run, font=font(fn, size)) + (2 * _sym_stroke(size, name) if fn != name else 0)
    return w


def draw_text(d, xy, text, name, size, fill):
    """Text with its top-left (ascender line) at xy, like ImageDraw.text; glyphs missing from the
    font are drawn from the symbols font on the same baseline (emboldened next to bold type)."""
    runs = _runs(text, name)
    if len(runs) == 1 and runs[0][1] == name:  # the plain case: exactly the first renderer's call
        d.text(xy, text, fill=fill, font=font(name, size))
        return
    x, y = xy
    base = y + font(name, size).getmetrics()[0]
    for run, fn in runs:
        f = font(fn, size)
        sw = _sym_stroke(size, name) if fn != name else 0
        d.text((x + sw, base), run, fill=fill, font=f, anchor="ls", stroke_width=sw, stroke_fill=fill)
        x += d.textlength(run, font=f) + 2 * sw


def fit_size(d, text, name, size, max_w, min_size=14):
    """The given size if the text fits max_w, else the largest smaller size that does."""
    s = size
    while s > min_size and text_width(d, text, name, s) > max_w:
        s -= 1
    return s


class Renderer:
    def __init__(self, song, track, eng_dir, chord_names=None):
        """song: song.Song; track: chords.ChordTrack; eng_dir: engraving dir (lines.json, column.png);
        chord_names: display text for a symbol written in song.json (section grids)."""
        self.song, self.track = song, track
        v = song.video
        self.W, self.H = v["size"]
        self.FPS = v["fps"]
        self.bars = song.timing.bars
        self.meter = song.timing.meter
        self.bar_by_n = {b["n"]: b for b in self.bars}
        self.sections = song.sections
        self.total_bars = self.sections[-1]["last"] - self.sections[0]["first"] + 1
        self.count_in = song.timing.count_in
        self.dots = (v["count_in_dots"] == "always" or
                     (v["count_in_dots"] == "auto" and self.count_in and not song.timing.count_in_even()))
        self.chord_names = chord_names or (lambda s: s)
        ldir = Path(eng_dir)
        import json
        self.linfo = json.loads((ldir / "lines.json").read_text())
        self.line_of_bar = {m["n"]: k for k, L in enumerate(self.linfo["lines"]) for m in L["measures"]}
        self.meas = {m["n"]: m for L in self.linfo["lines"] for m in L["measures"]}
        self.column = np.array(Image.open(ldir / self.linfo["column"]).convert("RGB"))
        self.line_y = [(L["y0"], L["col_staff_top"], L["col_staff_bottom"]) for L in self.linfo["lines"]]
        self.VIEW_H = v["lines_h"]
        self.lines_y = v["lines_y"]
        L_ = self.linfo["lines"]
        self.line_t = [self.bar_by_n[L["bars"][0]]["t0"] if L["bars"][0] in self.bar_by_n else 1e9 for L in L_]
        self.line_t_end = [self.bar_by_n[L["bars"][-1]]["t1"] if L["bars"][-1] in self.bar_by_n else 1e9 for L in L_]
        self._y0 = [y for y, _, _ in self.line_y]
        self._y1 = [L["y1"] for L in L_]
        self.hpages, a = [], 0  # halfpage: pages without overlap, lines restacked with even gaps
        while a < len(self._y0):
            b = a
            while b + 1 < len(self._y0) and sum(self._y1[k] - self._y0[k] for k in range(a, b + 2)) + \
                    MIN_GAP * (b + 1 - a) <= self.VIEW_H:
                b += 1
            self.hpages.append((a, b))
            a = b + 1

    # ------------------------------------------------------------------ helpers
    def current_bar(self, t):
        return self.song.timing.bar_at(t)

    def section_of(self, bar_n):
        for s in self.sections:
            if s["first"] <= bar_n <= s["last"]:
                return s
        return self.sections[0]

    def grid_cells(self, sec):
        """One cell per bar: [(beat, name)] (a section "grid" = a repeating vamp shown as a short loop)."""
        if "grid" in sec:
            return [[(0.0, self.chord_names(c))] if c else [] for c in sec["grid"]]
        return [self.track.cells(n) for n in range(sec["first"], sec["last"] + 1)]

    @staticmethod
    def grid_index(sec, bar_n):
        if "grid" in sec:
            return (bar_n - sec["first"]) % len(sec["grid"])
        return bar_n - sec["first"]

    def stack(self, first, last, height, spread=True):
        """{line: y offset} placing lines first..last from the top with even gaps (spread to fill
        height, at most 70 px), plus the composed image"""
        hs = [self._y1[k] - self._y0[k] for k in range(first, last + 1)]
        n = len(hs)
        gap = min((height - sum(hs)) / n, 70) if spread else MIN_GAP
        gap = max(gap, 0)
        pos, y = {}, gap / 2
        img = np.full((height, self.column.shape[1], 3), 255, np.uint8)
        for k, h in zip(range(first, last + 1), hs):
            y0 = int(round(y))
            seg = self.column[int(self._y0[k]):int(self._y0[k]) + int(min(h, height - y0))]
            if seg.shape[0] > 0:
                img[y0:y0 + seg.shape[0]] = seg
            pos[k] = y0
            y += h + gap
        return pos, img

    def halfpage_state(self, t, c):
        """(page index, top replaced by the next page?, separator alpha, separator y)"""
        hp, lines = self.hpages, self.linfo["lines"]
        p = next((i for i, (a, b) in enumerate(hp) if a <= c <= b), 0)
        a, b = hp[p]
        pos, _ = self.stack(a, b, self.VIEW_H)
        top_next = p + 1 < len(hp) and c == b and t >= self.bar_by_n[lines[b]["bars"][-1]]["t0"]
        alpha, sep_y = 0.0, pos[b] - 8
        if p + 1 < len(hp) and c == b:  # fade in from the middle of the page's last line
            t_mid = (self.line_t[b] + self.line_t_end[b]) / 2
            alpha = min(max((t - t_mid) / 1.0, 0.0), 1.0)
        elif p > 0 and c == a:  # fade out over the first bar of the new page
            first_bar = self.bar_by_n[lines[a]["bars"][0]]
            alpha = 1.0 - min(max((t - first_bar["t0"]) / (first_bar["t1"] - first_bar["t0"]), 0.0), 1.0)
            sep_y = pos[b] - 8
        return p, top_next, alpha, sep_y

    # ------------------------------------------------------------------ drawing
    def draw_lines(self, frame, t, bar, bar_n):
        W, y_top, VIEW_H = self.W, self.lines_y, self.VIEW_H
        sp = self.linfo["space_px"]
        lx, cw_ = (W - self.column.shape[1]) // 2, self.column.shape[1]
        c = self.line_of_bar.get(bar_n, 0) if t >= self.bars[0]["t0"] else 0
        p, top_next, alpha, sep_y = self.halfpage_state(t, c)
        a, b = self.hpages[p]
        pos, img = self.stack(a, b, VIEW_H)
        if top_next:  # last bar of the page: the lines above are already the next page
            na, nb = self.hpages[p + 1]
            npos, nimg = self.stack(na, nb, VIEW_H)
            img[:int(sep_y)] = nimg[:int(sep_y)]
        frame[y_top:y_top + VIEW_H, lx:lx + cw_] = img
        if alpha > 0:
            sy = y_top + int(sep_y) - 3
            band = frame[sy:sy + 6, lx:lx + cw_].astype(np.float32)
            frame[sy:sy + 6, lx:lx + cw_] = (band * (1 - alpha) + np.array(SEP) * alpha).astype(np.uint8)
        st = self.line_y[c][1] - self._y0[c] + pos[c] + y_top
        sb = self.line_y[c][2] - self._y0[c] + pos[c] + y_top
        frame[int(st - 2 * sp):int(sb + 2 * sp), max(lx - 14, 2):max(lx - 6, 10)] = ORANGE
        if bar and bar_n in self.meas:
            m = self.meas[bar_n]
            hx0, hx1 = int(lx + m["x0"] - 4), int(lx + m["x1"] + 2)
            hy0, hy1 = max(int(st - 4.0 * sp), y_top), min(int(sb + 2.5 * sp), y_top + VIEW_H)
            region = frame[hy0:hy1, hx0:hx1].astype(np.float32)
            frame[hy0:hy1, hx0:hx1] = (region * HILITE).astype(np.uint8)
        return frame

    def draw_header(self, d, t, bar, prog, bar_n):
        """No title. Song progress pinned to the top edge; below it a chord grid 8 bars wide (one
        8-bar phrase per row) and, on the right, the current chord with the next one beside it."""
        W, sections, total_bars = self.W, self.sections, self.total_bars
        f_prog = font("sans_bold", 22)
        ph = 30  # progress bar
        sec_now = self.section_of(bar_n)
        for s_ in sections:
            a = W * (s_["first"] - sections[0]["first"]) / total_bars
            b = W * (s_["last"] + 1 - sections[0]["first"]) / total_bars - 3
            d.rectangle([a, 0, b, ph], fill=RED if s_ is sec_now else RED_LIGHT)
            tw = d.textlength(s_["name"], font=f_prog)
            if tw <= b - a - 4:
                d.text(((a + b - tw) / 2, 2), s_["name"], fill="white", font=f_prog)
            else:  # a short section: smaller label, or none
                sz = fit_size(d, s_["name"], "sans_bold", 22, b - a - 4, 12)
                tw = d.textlength(s_["name"], font=font("sans_bold", sz))
                if tw <= b - a - 2:
                    d.text(((a + b - tw) / 2, 2 + (22 - sz) / 2), s_["name"], fill="white", font=font("sans_bold", sz))
        if bar:
            px = W * (bar_n - sections[0]["first"] + prog) / total_bars
            d.rectangle([px - 2, 0, px + 2, ph + 6], fill=ORANGE)
            d.polygon([(px - 8, ph + 12), (px + 8, ph + 12), (px, ph + 3)], fill=ORANGE)

        # chord grid, 8 per row
        cols, cw, ch, gx, gy = 8, 150, 48, 92, 48
        d.rectangle([20, gy, 80, gy + ch], fill=RED)
        sz = fit_size(d, sec_now["name"], "sans_bold", 22, 56, 12)
        tw = d.textlength(sec_now["name"], font=font("sans_bold", sz))
        d.text((50 - tw / 2, gy + 11 + (22 - sz) / 2), sec_now["name"], fill="white", font=font("sans_bold", sz))
        cells = self.grid_cells(sec_now)
        cur = self.grid_index(sec_now, bar_n) if bar else -1
        rows = math.ceil(len(cells) / cols)
        max_rows = max(1, int((self.lines_y - gy - 6) // ch))
        row0 = 0
        if rows > max_rows:  # long section: a window of rows following the playhead (one row behind)
            row0 = min(max((cur // cols if cur >= 0 else 0) - 1, 0), rows - max_rows)
        for i, cell in enumerate(cells):
            r = i // cols
            if not row0 <= r < row0 + max_rows:
                continue
            cx, cy = gx + (i % cols) * cw, gy + (r - row0) * ch
            if i == cur:
                d.rectangle([cx, cy, cx + cw, cy + ch], fill=YEL_TINT)
                d.rectangle([cx, cy, cx + cw * prog, cy + ch], fill=YEL_FILL)
            d.rectangle([cx, cy, cx + cw, cy + ch], outline=GREY, width=2)
            self.draw_cell(d, cell, cx, cy, cw, ch)

        # now -> next (or the count-in)
        nx, ny = gx + cols * cw + 60, 22
        if t < self.bars[0]["t0"]:
            self.draw_count_in(d, t, nx, ny)
        else:
            name = self.track.current(t) or "N.C."
            nxt = self.track.next_after(t, bar_n)
            self.draw_now_next(d, name, nxt, nx, ny)

    def draw_cell(self, d, cell, cx, cy, cw, ch):
        if not cell:
            return
        if len(cell) == 1 and cell[0][0] == 0:
            name = cell[0][1]
            if name:
                sz = fit_size(d, name, "sans_bold", 30, cw - 20)
                draw_text(d, (cx + 14, cy + 7 + (30 - sz) * 0.7), name, "sans_bold", sz, TEXT)
            return
        # several chords in the bar: the cell is split at each chord's beat; two chords whose names
        # don't fit side by side at a readable size go diagonally (first top left, second bottom right,
        # as in a French "grille")
        mt = float(getattr(self, "meter", 4))
        parts = [(beat, name, cx + cw * beat / mt, cx + cw * (cell[j + 1][0] / mt if j + 1 < len(cell) else 1))
                 for j, (beat, name) in enumerate(cell)]
        if cell[0][0] > 0:  # nothing on beat 1: the chord before goes on
            parts.insert(0, (0.0, "", cx, parts[0][2]))
        side = min([fit_size(d, n, "sans_bold", 30, x1 - x0 - 10, 13) for _, n, x0, x1 in parts if n] or [30])
        if len(parts) == 2 and side < 20:
            d.line([(cx + 10, cy + ch - 5), (cx + cw - 10, cy + 5)], fill=GREY_LIGHT, width=2)
            (_, n1, _, _), (_, n2, _, _) = parts
            if n1:
                s1 = fit_size(d, n1, "sans_bold", 22, cw * 0.68, 13)
                draw_text(d, (cx + 6, cy + 2), n1, "sans_bold", s1, TEXT)
            if n2:
                s2 = fit_size(d, n2, "sans_bold", 22, cw * 0.68, 13)
                w2 = text_width(d, n2, "sans_bold", s2)
                draw_text(d, (cx + cw - 6 - w2, cy + ch - 3 - s2 * 1.12), n2, "sans_bold", s2, TEXT)
            return
        for j, (beat, name) in enumerate(cell):
            x0 = cx + cw * beat / mt
            x1 = cx + cw * (cell[j + 1][0] / mt if j + 1 < len(cell) else 1)
            if beat > 0:
                d.line([(x0, cy + 8), (x0, cy + ch - 8)], fill=GREY_LIGHT, width=2)
            if name:  # one type size for the whole cell
                draw_text(d, (x0 + 5, cy + 7 + (30 - side) * 0.7), name, "sans_bold", side, TEXT)

    def draw_now_next(self, d, name, nxt, nx, ny):
        avail = self.W - nx - 16
        s_now, s_arrow, s_next = 144, 60, 66
        need = text_width(d, name, "serif_bold", 144)
        if nxt:
            need += 30 + d.textlength("→", font=font("symbols", 60)) + 14 + text_width(d, nxt, "serif_bold", 66)
        k = min(1.0, avail / need)
        if k < 1.0:  # too wide for the panel: everything smaller, baseline kept
            s_now, s_arrow, s_next = (max(12, int(s * k)) for s in (144, 60, 66))
        dy = font("serif_bold", 144).getmetrics()[0] - font("serif_bold", s_now).getmetrics()[0]
        draw_text(d, (nx, ny + dy), name, "serif_bold", s_now, TEXT)
        if nxt:
            ax = nx + text_width(d, name, "serif_bold", s_now) + 30 * s_now / 144
            d.text((ax, ny + dy + 66 * s_now / 144), "→", fill=GREY, font=font("symbols", s_arrow))
            draw_text(d, (ax + d.textlength("→", font=font("symbols", s_arrow)) + 14 * s_now / 144,
                          ny + dy + 64 * s_now / 144), nxt, "serif_bold", s_next, GREY)

    def draw_count_in(self, d, t, nx, ny):
        f_now, f_next = font("serif_bold", 144), font("sans", 34)
        clicks = [c for c in self.count_in if c["t"] <= t]
        lab_w = d.textlength("4", font=f_now)
        if clicks:
            label = clicks[-1]["label"]
            d.text((nx, ny), label, fill=RED, font=f_now)
            if len(label) > 1:  # single digits keep the first renderer's caption place
                lab_w = max(lab_w, d.textlength(label, font=f_now))
            d.text((nx + lab_w + 30, ny + 72), "count-in", fill=GREY, font=f_next)
        if self.dots and self.count_in:  # one dot per click, spaced as the clicks are in time
            widest = max([d.textlength("4", font=f_now)] + [d.textlength(c["label"], font=f_now) for c in self.count_in])
            x0, x1, y = nx + widest + 40, self.W - 50, ny + 142
            ts = [c["t"] for c in self.count_in]
            span = max(ts[-1] - ts[0], 1e-6)
            for k, tc in enumerate(ts):
                x = x0 + (x1 - x0) * (tc - ts[0]) / span
                if tc <= t:
                    r = 12 if k == len(clicks) - 1 else 8
                    d.ellipse([x - r, y - r, x + r, y + r], fill=RED)
                else:
                    d.ellipse([x - 8, y - 8, x + 8, y + 8], outline=GREY, width=3)

    def frame(self, t):
        img = Image.new("RGB", (self.W, self.H), "white")
        d = ImageDraw.Draw(img)
        bar, prog = self.current_bar(t)
        bar_n = bar["n"] if bar else (self.bars[0]["n"] if t < self.bars[0]["t0"] else self.bars[-1]["n"])
        self.draw_header(d, t, bar, prog, bar_n)
        return self.draw_lines(np.array(img), t, bar, bar_n)

    def still(self, t, out):
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(self.frame(t)).save(out)

    def encode(self, audio, out, start, end, fade=0.0, log=print):
        """Frames + audio -> MP4: H.264 High@L4.0 (the tablet's player refuses Level 5.0; VBV capped to
        the level's limits), BT.709 tagged; AAC-LC 44.1 kHz. Nothing else: a Logic bounce's tempo
        markers (WAV cue points) would otherwise become a chapter text track."""
        dur = end - start
        v = self.song.video
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        cmd = [config.ffmpeg(), "-v", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.W}x{self.H}", "-r", str(self.FPS), "-i", "-",
               "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(audio),
               "-map", "0:v", "-map", "1:a:0", "-map_chapters", "-1", "-map_metadata", "-1",
               "-c:v", "libx264", "-preset", "medium", "-crf", str(v["crf"]),
               "-profile:v", "high", "-level", "4.0", "-maxrate", "20M", "-bufsize", "25M",
               "-vf", "scale=out_color_matrix=bt709:out_range=tv,setparams=color_primaries=bt709:color_trc=bt709:"
                      "colorspace=bt709:range=tv", "-pix_fmt", "yuv420p",
               "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
        if fade > 0:
            cmd += ["-af", f"afade=t=out:st={max(dur - fade, 0):.3f}:d={fade}"]
        cmd += ["-c:a", "aac", "-b:a", v["audio_bitrate"], "-ar", "44100", "-shortest", str(out)]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        n = int(round(dur * self.FPS))
        step = max(1, n // 4)
        for i in range(n):
            p.stdin.write(self.frame(start + i / self.FPS).tobytes())
            if log and i and i % step == 0:
                log(f"  {out.name if hasattr(out, 'name') else out}: {100 * i // n}%")
        p.stdin.close()
        if p.wait():
            raise SystemExit(f"ffmpeg failed writing {out}")
        return n
