"""Engrave the score as screen-wide LINES for the video (port of scripts/engrave_lines.py +
scripts/engrave_lines_split.py, batched).

Pass 1 (layout): MuseScore lays the whole score out in systems exactly one view wide on one tall
page -> the line breaks (bars per line), staff space and band height. The same launch also saves
the score as .mscz: MuseScore's own reading of every chord symbol (for the header).
Pass 2 (split): every line's bars are excerpted with music21 (clef + key, chords, bar numbers;
8vb lines and slurs re-created, time signature only on line 1) and engraved alone at full width.
All lines go into ONE launch per spacingDensity level: lines that wrap are retried with a denser
spacing in the next launch (1.0, 1.1, 1.2, 1.35, 1.5). The tight images are stacked into
column.png; lines.json holds per line its bars with x0/x1 and the staff position.

Each engraving lives in WORK/engrave/<hash of score + settings + styles + MuseScore>/ and is reused
when complete (done.json); nothing is ever deleted or overwritten.
"""
import copy
import json
import math
import re
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image

from . import config, musescore, styles
from .score import _num, _walk, sha

ENGRAVER_VERSION = "6"  # 6: one-bar lines borrow the bar-position scale of the other lines
DENSITIES = (1.0, 1.1, 1.2, 1.35, 1.5)
CREDIT_PATS = (r"<credit\b.*?</credit>", r"<work>.*?</work>", r"<movement-title>.*?</movement-title>",
               r'<creator type="composer">.*?</creator>')


def _strip_credits(t):
    for pat in CREDIT_PATS:
        t = re.sub(pat, "", t, flags=re.S)
    return t


def find_done(base):
    """A complete engraving for this key, or the first free directory to make one in."""
    for i in range(100):
        d = base if i == 0 else base.with_name(f"{base.name}.{i}")
        if (d / "done.json").exists():
            return d, True
        if not d.exists():
            return d, False
    raise SystemExit(f"too many unfinished engravings next to {base}")


def engrave(source_xml, work, view_w=1880, space_px=20, band_sp=17, tight_gap=4.5, spelling="german",
            log=print):
    """Engrave (or reuse) the cleaned MusicXML text. Returns the engraving directory (lines.json,
    column.png, chords_mscz.json)."""
    n_bars = len(re.findall(r"<measure(?=[\s>])", source_xml))
    dpi = styles.dpi_for(space_px)
    page_h = 80 if n_bars <= 150 else int(math.ceil(n_bars * 0.55))
    key_src = json.dumps({
        "v": ENGRAVER_VERSION, "score": sha(source_xml, 64), "view_w": view_w, "space_px": space_px,
        "band_sp": band_sp, "gap": tight_gap, "spelling": spelling, "page_h": page_h,
        "layout": styles.layout_style(view_w, dpi, band_sp, tight_gap, spelling, page_h),
        "line": [styles.line_style(view_w, dpi, d, spelling) for d in DENSITIES],
        "densities": DENSITIES, "mscore": config.tool_fingerprint(config.mscore()),
    }, sort_keys=True)
    d, done = find_done(Path(work) / "engrave" / sha(key_src))
    if done:
        log(f"engraving: cached {d}")
        return d
    d.mkdir(parents=True)
    (d / "key.json").write_text(key_src)
    src = d / "source.musicxml"
    src.write_text(source_xml, encoding="utf-8")
    layout = layout_pass(d / "layout", src, view_w, space_px, band_sp, tight_gap, spelling, page_h, log)
    split_pass(d, src, layout, view_w, space_px, spelling, log)
    (d / "done.json").write_text(json.dumps({"launches": musescore.summary()}) + "\n")
    return d


# ------------------------------------------------------------------ pass 1

def layout_pass(ld, score, view_w, space_px, band_sp, tight_gap, spelling, page_h, log):
    ld.mkdir(parents=True)
    dpi = styles.dpi_for(space_px)
    style = ld / "lines.mss"
    style.write_text(styles.layout_style(view_w, dpi, band_sp, tight_gap, spelling, page_h))
    src = ld / "lines_src.musicxml"  # no title/composer frame above line 1
    src.write_text(_strip_credits(score.read_text(encoding="utf-8")), encoding="utf-8")
    # no -r: MuseScore writes .mpos coordinates at the PNG resolution when -r is given (the geometry
    # code needs its native 1200/in units, as the first pipeline produced them); no PNG is needed here
    musescore.run_job(ld, [{"in": src, "out": [ld / "page.svg", ld / "page.mpos", ld / "mscz" / "score.mscz"]}],
                      style=style, name="layout")
    pages = musescore.page_files(ld / "page.svg")
    if len(pages) != 1:
        raise SystemExit(f"layout pass: expected one page, got {len(pages)} (page height {page_h} in)")
    svg = pages[0].read_text()
    ys = sorted({round(float(y), 1) for y in re.findall(r'<polyline class="StaffLines"[^>]*points="[\d.]+,([\d.]+)', svg)})
    systems = [ys[i:i + 5] for i in range(0, len(ys), 5)]
    if any(len(s) != 5 for s in systems):
        raise SystemExit("layout pass: staff lines don't group into 5-line systems (one staff only)")
    sp = (systems[0][4] - systems[0][0]) / 4
    els = sorted(((float(e.get("x")), float(e.get("y")), float(e.get("sx")), float(e.get("sy")))
                  for e in ET.parse(ld / "page.mpos").getroot().iter("element")), key=lambda v: (v[1], v[0]))
    a = (4 * sp) / els[0][3]  # mpos measure height = staff height
    by = systems[0][0] - a * els[0][1]
    scale = dpi / styles.UNITS_PER_IN
    info = {"space_px": sp * scale, "band_h": int(round(band_sp * sp * scale)), "width": view_w, "lines": []}
    n = 0
    for s in systems:
        row = [e for e in els if abs(a * e[1] + by - s[0]) < sp]
        if not row:
            raise SystemExit("layout pass: a system without measures")
        info["lines"].append({"bars": [n + 1, n + len(row)]})
        n += len(row)
    (ld / "lines.json").write_text(json.dumps(info, indent=1))
    log(f"layout: {len(systems)} lines, {n} bars, staff space {sp * scale:.2f}px, dpi {dpi}; "
        f"bars per line {[L['bars'][1] - L['bars'][0] + 1 for L in info['lines']]}")
    return info


# ------------------------------------------------------------------ pass 2

def _note_keys(measure, div):
    """[(key, note element)] with key = (onset in quarters, step, alter, octave, occurrence)."""
    seen, out = {}, []
    for el, pos, div in _walk(measure, div):
        if el.tag != "note" or el.find("pitch") is None:
            continue
        p = el.find("pitch")
        k = (pos / div, p.findtext("step"), float(p.findtext("alter") or 0), p.findtext("octave"),
             el.find("grace") is not None)
        seen[k] = seen.get(k, -1) + 1
        out.append((k + (seen[k],), el))
    return out, div


def _harm_sig(measure, div):
    """What MuseScore makes of each chord symbol: position, root, kind (+ text), degrees, bass."""
    def t(h, path, default=None):
        v = h.findtext(path)
        return default if v is None else v.strip()
    sig = []
    for pos, h in _harm_positions(measure, div):
        k = h.find("kind")
        sig.append((pos, t(h, "root/root-step"), float(t(h, "root/root-alter", "0")),
                    None if k is None else (k.text or "").strip(), None if k is None else k.get("text"),
                    tuple((t(g, "degree-value"), float(t(g, "degree-alter", "0")), t(g, "degree-type"))
                          for g in h.findall("degree")),
                    t(h, "bass/bass-step"), float(t(h, "bass/bass-alter", "0"))))
    return sig


def fidelity_fix(ex_text, src_measures, log):
    """music21's excerpt round trip re-computes accidentals and counts chord-symbol pitches as if they
    were notes (a B♭7 symbol puts a natural sign on a later A). Make every note's <accidental> and the
    chord symbols identical to the source score. Returns the text unchanged when nothing differs."""
    root = ET.fromstring(ex_text.encode("utf-8"))
    part = root.find("part")
    changed = []
    div_e = div_s = 1
    for m in part.findall("measure"):
        src = src_measures.get(m.get("number"))
        if src is None:
            continue
        smeas, div_s0 = src
        ek, div_e2 = _note_keys(m, div_e)
        sk, _ = _note_keys(smeas, div_s0)
        smap = dict(sk)
        for k, el in ek:
            s_el = smap.get(k)
            if s_el is None:
                continue
            a_e, a_s = el.find("accidental"), s_el.find("accidental")
            se = None if a_e is None else ((a_e.text or "").strip(), dict(a_e.attrib))
            ss = None if a_s is None else ((a_s.text or "").strip(), dict(a_s.attrib))
            if se != ss:
                if a_e is not None:
                    el.remove(a_e)
                if a_s is not None:  # <accidental> goes after <type>/<dot>
                    kids = list(el)
                    idx = max([i for i, c in enumerate(kids) if c.tag in ("type", "dot")] or [len(kids) - 1]) + 1
                    el.insert(idx, copy.deepcopy(a_s))
                changed.append(f"bar {m.get('number')}: accidental {se} -> {ss}")
        if _harm_sig(m, div_e) != _harm_sig(smeas, div_s0):
            # replace the excerpt's chord symbols by the source's, placed by offset from the bar start
            for h in [c for c in m if c.tag == "harmony"]:
                m.remove(h)
            insert_at = next((i for i, c in enumerate(list(m)) if c.tag not in ("attributes", "print")), len(m))
            for pos, h in reversed(_harm_positions(smeas, div_s0)):
                h2 = copy.deepcopy(h)
                for o in h2.findall("offset"):
                    h2.remove(o)
                off = ET.SubElement(h2, "offset")
                off.text = str(int(round(pos * div_e2)))
                m.insert(insert_at, h2)
            changed.append(f"bar {m.get('number')}: chord symbols restored from the source")
        div_e = div_e2
    if not changed:
        return ex_text, []
    body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + body, changed


def _harm_positions(measure, div):
    out = []
    for el, pos, div in _walk(measure, div):
        if el.tag == "harmony":
            out.append(((pos + _num(el.findtext("offset"))) / div, el))
    return out


def _source_measures(score_path):
    root = ET.parse(score_path).getroot()
    out, div = {}, 1
    for m in root.find("part").findall("measure"):
        out[m.get("number")] = (m, div)
        for el, _, div in _walk(m, div):
            pass
    return out


OTTAVA_TYPE = {("up", "8"): "8vb", ("down", "8"): "8va", ("up", "15"): "15mb", ("down", "15"): "15ma",
               ("up", "22"): "22mb", ("down", "22"): "22ma"}


def octave_spans(score_path):
    """8va/8vb lines read from the MusicXML itself (music21 attaches a line that starts at a grace note
    to the wrong notes - a MuseScore export lost a 4-bar 8vb passage that way). Membership follows
    document order, as in the file: everything between the start and the stop direction.
    Returns (types [per span], {element key: span index}) with keys as _m21_keys makes them."""
    root = ET.parse(score_path).getroot()
    types, member, open_, div = [], {}, {}, 1
    for i, m in enumerate(root.find("part").findall("measure"), start=1):
        seen = {}
        for el, pos, div in _walk(m, div):
            if el.tag == "direction":
                for o in el.iter("octave-shift"):
                    num, typ = o.get("number", "1"), o.get("type")
                    if typ in ("up", "down"):
                        types.append(OTTAVA_TYPE.get((typ, o.get("size", "8")), "8vb" if typ == "up" else "8va"))
                        open_[num] = len(types) - 1
                    elif typ == "stop":
                        open_.pop(num, None)
                continue
            if el.tag == "harmony":
                key = (i, (pos + _num(el.findtext("offset"))) / div, "h")
            elif el.tag == "note" and el.find("pitch") is not None:
                p = el.find("pitch")
                key = (i, pos / div, "n", p.findtext("step"), float(p.findtext("alter") or 0),
                       int(p.findtext("octave")), el.find("grace") is not None)
            else:
                continue
            seen[key] = seen.get(key, -1) + 1
            if open_:
                member[key + (seen[key],)] = max(open_.values())
    return types, member


def _m21_keys(n, meas, seen):
    """Keys of a music21 note/chord/chord symbol as octave_spans makes them (a chord: one per pitch)."""
    from fractions import Fraction

    from music21 import harmony
    q = Fraction(n.getOffsetInHierarchy(meas))
    if isinstance(n, harmony.Harmony):
        bases = [(meas.number, q, "h")]
    else:
        ps = n.pitches if n.isChord else [n.pitch]
        bases = [(meas.number, q, "n", p.step, float(p.alter), p.octave, n.duration.isGrace) for p in ps]
    out = []
    for b in bases:
        seen[b] = seen.get(b, -1) + 1
        out.append(b + (seen[b],))
    return out


def write_excerpts(score, lines, sd, log=print):
    """One MusicXML per line (bars a..b) in sd: lNN.m21.musicxml as music21 wrote it, lNN.musicxml
    as engraved. Returns (paths, list of fidelity fixes)."""
    from music21 import converter, spanner, stream
    full = converter.parse(str(score))
    src_measures = _source_measures(score)
    types, member = octave_spans(score)
    xmls, fixes = [], []
    for k, L in enumerate(lines):
        a, b = L["bars"]
        ex = full.measures(a, b, collect=("Clef", "KeySignature"))
        # music21 usually drops spanners from excerpts but sometimes keeps the score's own Ottavas
        # (seen in a test score) - remove any it kept, then re-create the 8vb lines (and slurs) over this line's
        # notes, so every 8vb run is written exactly once. (.notes includes chord symbols; music21's own
        # Ottava spanners held them too - it decides where the line's end is written)
        for st in list(ex.recurse(includeSelf=True, streamsOnly=True)):
            for o in list(st.getElementsByClass(spanner.Ottava)):
                st.remove(o)
        ids = {id(n): n for n in ex.recurse().notes}
        span_of, seen = {}, {}
        for n in ex.recurse().notes:
            meas = n.getContextByClass(stream.Measure)
            hits = [member[key] for key in _m21_keys(n, meas, seen) if key in member]
            if hits:
                span_of[id(n)] = hits[0]
        for s, typ in enumerate(types):
            els = [n for n in ex.recurse().notes if span_of.get(id(n)) == s]
            if els:
                no = spanner.Ottava(type=typ, transposing=False)
                no.addSpannedElements(els)
                ex.parts[0].insert(0, no)
        for o in full.parts[0].spanners.getElementsByClass("Slur"):
            els = [n for n in o.getSpannedElements() if id(n) in ids]
            if len(els) > 1:
                ex.parts[0].insert(0, spanner.Slur(els))
        if k:  # the time signature only at the start of the piece
            for ts in list(ex.recurse().getElementsByClass("TimeSignature")):
                ts.activeSite.remove(ts)
        raw = sd / f"l{k:02d}.m21.musicxml"
        ex.write("musicxml", fp=str(raw))
        t = _strip_credits(raw.read_text(encoding="utf-8"))
        t = re.sub(r'<direction placement="above">(\s*<direction-type>\s*<octave-shift[^>]*type="up")',
                   r'<direction placement="below">\1', t)  # 8vb below the staff
        t, ch = fidelity_fix(t, src_measures, log)
        fixes += [f"line {k}: {c}" for c in ch]
        xml = sd / f"l{k:02d}.musicxml"
        xml.write_text(t, encoding="utf-8")
        xmls.append(xml)
    if fixes:
        (sd / "fidelity_fixes.txt").write_text("\n".join(fixes) + "\n")
        log(f"split: {len(fixes)} music21 round-trip changes undone (see {sd / 'fidelity_fixes.txt'})")
    return xmls, fixes


def split_pass(d, score, layout, view_w, space_px, spelling, log):
    sd = d / "split"
    sd.mkdir()
    dpi = styles.dpi_for(space_px)
    lines = layout["lines"]
    xmls, _ = write_excerpts(score, lines, sd, log)

    # per spacing density: one launch for the vector outputs of every line still wrapping (svg = the
    # wrap test + bar lines, mpos = bar boxes; both without -r, see layout_pass), then one launch
    # with -r for the PNGs of the lines that fit
    pending, done = list(range(len(lines))), {}
    for density in DENSITIES:
        dd = sd / f"d{density}"
        dd.mkdir()
        style = dd / "line.mss"
        style.write_text(styles.line_style(view_w, dpi, density, spelling))
        musescore.run_job(dd, [{"in": xmls[k], "out": [dd / f"l{k:02d}.svg", dd / f"l{k:02d}.mpos"]} for k in pending],
                          style=style, name="vector")
        still, fit = [], []
        for k in pending:
            svgs = musescore.page_files(dd / f"l{k:02d}.svg")
            s = svgs[0].read_text()
            ys = sorted({round(float(y), 1) for y in re.findall(r'<polyline class="StaffLines"[^>]*points="[\d.]+,([\d.]+)', s)})
            if len(svgs) == 1 and len(ys) == 5:
                done[k] = (dd, s, ys, density)
                fit.append(k)
            else:
                still.append(k)
        if fit:
            musescore.run_job(dd, [{"in": xmls[k], "out": [dd / f"l{k:02d}.png"]} for k in fit],
                              style=style, dpi=dpi, name="raster")
        log(f"split: density {density}: {len(fit)} of {len(pending)} lines fit")
        pending = still
        if not pending:
            break
    if pending:
        raise SystemExit("lines that don't fit on one line even at the densest spacing: "
                         + ", ".join(f"{lines[k]['bars'][0]}-{lines[k]['bars'][1]}" for k in pending))

    scale = dpi / styles.UNITS_PER_IN
    left = int(styles.MARGIN_IN * dpi)

    def bar_geometry(k):
        """mpos boxes and svg bar lines of line k (bar x positions are mapped onto the svg via the bar lines)."""
        dd, s, _, _ = done[k]
        els = sorted(((float(e.get("x")), float(e.get("sx"))) for e in ET.parse(dd / f"l{k:02d}.mpos").getroot().iter("element")))
        bl = sorted({round(float(x), 1) for x in re.findall(r'<polyline class="BarLine"[^>]*points="([\d.]+),', s)})
        rights = np.array([x + sx for x, sx in els])
        return els, bl, rights, min(len(rights), len(bl))
    # the mpos -> svg scale is the same on every line (same style and resolution): a one-bar line, whose
    # single bar line cannot fix both scale and offset, borrows the scale of the multi-bar lines
    slopes = []
    for k in range(len(lines)):
        _, bl, rights, n = bar_geometry(k)
        if n >= 2:
            slopes.append(np.polyfit(rights[-n:], np.array(bl[-n:]), 1)[0])
    common_fa = float(np.median(slopes)) if slopes else None
    imgs, out_lines = [], []
    for k, L in enumerate(lines):
        a, b = L["bars"]
        dd, s, ys, density = done[k]
        page = Image.open(musescore.page_files(dd / f"l{k:02d}.png")[0]).convert("RGB")
        page = page.crop((left, 0, left + view_w, page.height))
        ink = np.where((np.asarray(page.convert("L")) < 200).any(1))[0]
        top, bot = max(ink[0] - 8, 0), min(ink[-1] + 8, page.height)
        img = page.crop((0, top, view_w, bot))
        els, bl, rights, n = bar_geometry(k)
        if n >= 2:
            fa, fb = np.polyfit(rights[-n:], np.array(bl[-n:]), 1)
        elif n == 1 and common_fa is not None:
            fa = common_fa
            fb = bl[-1] - fa * rights[-1]
        else:  # a song of one-bar lines only: the old one-point fit
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", np.exceptions.RankWarning)
                fa, fb = np.polyfit(rights[-n:], np.array(bl[-n:]), 1)
        meas = [{"n": a + i, "x0": (fa * x + fb) * scale - left, "x1": (fa * (x + sx) + fb) * scale - left}
                for i, (x, sx) in enumerate(els)]
        if len(meas) != b - a + 1:
            raise SystemExit(f"line {k}: {len(meas)} bars engraved, expected {b - a + 1}")
        imgs.append(img)
        out_lines.append({"bars": [a, b], "measures": meas, "h": img.height,
                          "staff_top": ys[0] * scale - top, "staff_bottom": ys[4] * scale - top,
                          "png": str(musescore.page_files(dd / f"l{k:02d}.png")[0].relative_to(d)),
                          "density": density})
    col = Image.new("RGB", (view_w, sum(i.height for i in imgs)), "white")
    y = 0
    for L, im in zip(out_lines, imgs):
        col.paste(im, (0, y))
        L.update(y0=y, y1=y + im.height, col_staff_top=y + L["staff_top"], col_staff_bottom=y + L["staff_bottom"])
        y += im.height
    col.save(d / "column.png")
    info = dict(layout)
    info.update(column="column.png", lines=out_lines, dpi=dpi)
    (d / "lines.json").write_text(json.dumps(info, indent=1))
    log(f"split: {len(out_lines)} lines engraved separately; heights {min(i.height for i in imgs)}-"
        f"{max(i.height for i in imgs)}px")
    return info
