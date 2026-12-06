"""Stage 3: notes.json -> quantized score text + MusicXML + MIDI (raw and quantized, with velocities).

Quantization works in grid ticks (24 per beat) on the song's beat grid (constant tempo or measured):
  lag       the player drags/rushes phrases: each onset's deviation from the nearest 8th is smoothed
            over +-lag_window beats (median) and that local lag is subtracted before snapping
  graces    come from extract.py; never quantized, written as grace notes before their main note
  runs      >= 4 notes faster than 16ths: laid out evenly as one unit back from their landing note
            (16ths / sextuplets / 32nds, from the run's speed)
  grid      each beat: 8ths, 16ths, 8th triplets, 16th sextuplets or 32nds, whichever fits that beat's
            onsets best (finer grids cost more, need more onsets; collisions are forbidden)
  ends      a note is held to the next onset only when the sound is continuous (gap < legato_gap);
            otherwise its own end is quantized and the rest is kept (no rest shorter than a 16th)
  voice 2   second-voice notes starting with a melody note join it as a chord, others form voice 2

usage: python -m stem2score.score SONG.json [--version v4]
writes out_dir/<version>/: score.txt, score.musicxml, quantized.mid, raw.mid, quant_report.tsv
"""
import argparse
import json
import math
from collections import Counter
from pathlib import Path

import mido

from .grid import load_song

TPB = 24
NAMES = {"sharp": ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "Bb", "B"]}
DUR_TOK = {96: "w", 72: "h.", 48: "h", 36: "q.", 24: "q", 18: "8.", 12: "8", 9: "16.", 6: "16", 3: "32",
           16: "qt", 8: "8t", 4: "16t"}
GRID_COST = {2: 0.0, 4: 0.004, 3: 0.008, 6: 0.012, 8: 0.016}
P0 = dict(lag_window=4.0, legato_gap=0.09, run_ioi=0.16, collide=0.08, min_rest=6, chord_min=3, chord_max=9,
          quantizer="dp", dp_window=0.45, dp_smooth=0.1, dp_abs=0.35, dp_metric=0.8, dp_ioi=0.5, feel_min=0.02)


def pname(m):
    return f"{NAMES['sharp'][m % 12]}{m // 12 - 1}"


# ----------------------------------------------------------------------------- grid choice
def choose_grids(fracs_by_beat, n_beats):
    grids = [2] * n_beats
    for g in range(n_beats):
        fr = fracs_by_beat.get(g, [])
        if not fr:
            continue
        c = {}
        for S, lam in GRID_COST.items():
            if S in (6, 8) and len(fr) < 3:
                continue
            if S == 3 and len(fr) < 2 and not (g > 0 and grids[g - 1] == 3):
                continue
            ks = [round(f * S) for f in fr]
            c[S] = sum((f - k / S) ** 2 for f, k in zip(fr, ks)) + lam + P0["collide"] * (len(ks) - len(set(ks)))
        grids[g] = min(c, key=c.get)
    return grids


def qtick(x, grids):
    best = None
    for g in (math.floor(x) - 1, math.floor(x), math.floor(x) + 1):
        if 0 <= g < len(grids):
            st = TPB // grids[g]
            for k in range(grids[g] + 1):
                t = g * TPB + k * st
                d = abs(x - t / TPB)
                if best is None or d < best[0]:
                    best = (d, t)
    return best[1]


# ----------------------------------------------------------------------------- notation splitting
def allowed(a, b, bar_start, beats_in_bar):
    d, r = b - a, a - bar_start
    rb = r % TPB
    same_beat = a // TPB == (b - 1) // TPB
    if a % 3 == 0 and b % 3 == 0:
        if rb == 0:
            return d in (3, 6, 9, 12, 18, 24, 36, 48, 72, 96)
        if rb == 12:
            return d in (3, 6, 12, 24)
        if rb % 6 == 0:
            return d in (3, 6, 9, 12) and same_beat
        return d in (3, 6, 9) and same_beat
    if a % 4 == 0 and b % 4 == 0:
        if d == 4 and same_beat:
            return True
        if d == 8 and same_beat and rb % 8 == 0:
            return True
        return d == 16 and rb in (0, 8)
    return False


def split(a, b, grids, bar_start, beats_in_bar):
    if allowed(a, b, bar_start, beats_in_bar):
        return [(a, b)]
    beat0 = (a // TPB) * TPB
    S = grids[min(a // TPB, len(grids) - 1)]
    st = TPB // S
    half = bar_start + (beats_in_bar // 2) * TPB if beats_in_bar % 2 == 0 else None
    cands = ([half] if half else []) + [beat0 + TPB]
    cands += [beat0 + ((a - beat0) // (2 * st) + 1) * 2 * st, beat0 + ((a - beat0) // st + 1) * st]
    cands += [beat0 + ((a - beat0) // q + 1) * q for q in (12, 8, 6, 4, 3)]
    for cut in cands:
        if cut and a < cut < b:
            return split(a, cut, grids, bar_start, beats_in_bar) + split(cut, b, grids, bar_start, beats_in_bar)
    return [(a, b)]


# ----------------------------------------------------------------------------- global (DP) quantizer
def pos_weight(t):
    """metrical cost of a tick position within its beat (simpler positions are cheaper)."""
    r = t % TPB
    if r == 0:
        return 0.0
    if r == 12:
        return 1.0
    if r in (6, 18):
        return 2.5
    if r in (8, 16):
        return 3.0
    if r in (4, 20):
        return 4.0
    return 4.5  # 32nds


def family(t):
    r = t % TPB
    if r % 12 == 0:
        return 0  # beat / half-beat: fits every grid
    return 1 if r % 3 == 0 else 2  # 1 = binary (16ths, 32nds), 2 = ternary (triplets, sextuplets)


COMMON_IOI = {3, 4, 6, 8, 12, 16, 18, 24, 36, 48, 72, 96}


def find_runs(mel, pos, P):
    """fast runs (>= 4 short notes faster than run_ioi) laid out evenly back from their landing note."""
    forced, forced_grid = {}, {}
    k = 0
    while k < len(mel):
        j = k
        while j + 1 < len(mel) and mel[j + 1]["s"] - mel[j]["s"] < P["run_ioi"] and mel[j + 1]["e"] - mel[j + 1]["s"] < 0.25:
            j += 1
        if j - k + 1 >= 4 and j + 1 < len(mel):
            if k > 0 and k - 1 not in forced and mel[k]["s"] - mel[k - 1]["s"] < 0.25 and mel[k - 1]["e"] - mel[k - 1]["s"] < 0.25:
                k -= 1
            n_run = j - k + 1
            # try 16ths / sextuplets / 32nds: keep the layout whose positions best match where the run's
            # notes really are (landing note fixed); a run may drag, so compare after removing the mean shift
            best = None
            for S in (4, 6, 8):
                step = TPB // S
                lg = 12 if S == 6 else 6
                land = round(pos[j + 1] * TPB / lg) * lg
                start = land - n_run * step
                xs = [(start + i * step) / TPB for i in range(n_run)]
                d = [pos[k + i] - xs[i] for i in range(n_run)]
                mu = sum(d) / len(d)
                err = sum((x - mu) ** 2 for x in d) / len(d) + 0.25 * mu ** 2 + {4: 0.0, 6: 0.002, 8: 0.004}[S]
                if best is None or err < best[0]:
                    best = (err, S, step, land, start)
            _, S, step, land_t, start_t = best
            prev_on = forced.get(k - 1, round(pos[k - 1] * 4) * 6 if k > 0 else None)
            if prev_on is None or start_t > prev_on:
                for i in range(n_run):
                    forced[k + i] = start_t + i * step
                forced[j + 1] = land_t
                for g in range(start_t // TPB, (land_t - 1) // TPB + 1):
                    forced_grid[g] = S
            k = j + 1
        else:
            k += 1
    return forced, forced_grid


def dp_onsets(beats, P, fixed=None):
    """Viterbi over the melody's onsets. Each note picks a grid tick near its raw position; costs:
    the lag (raw - quantized) changing between neighbours (smooth drag/push is fine, a note moved
    relative to its neighbours is not), the lag's size (weak), the position's metrical simplicity,
    and uncommon note values. A beat commits to binary (16ths/32nds) or ternary (triplets/
    sextuplets) positions: the state remembers that, so a beat never mixes the two."""
    ss, sa, lam, ioi_pen = P["dp_smooth"], P["dp_abs"], P["dp_metric"], P["dp_ioi"]
    cands = []
    for i, b in enumerate(beats):
        if fixed and i in fixed:
            cands.append([fixed[i]])  # a note of an evenly laid-out run
            continue
        lo, hi = int(math.floor((b - P["dp_window"]) * TPB)), int(math.ceil((b + P["dp_window"]) * TPB))
        cands.append([t for t in range(lo, hi + 1) if t % 3 == 0 or t % 4 == 0])
    INF = 1e18
    # state: (candidate index, family of the beat so far 0/1/2)
    cost = {}
    for k, t in enumerate(cands[0]):
        cost[(k, family(t))] = (beats[0] - t / TPB) ** 2 / sa ** 2 + lam * pos_weight(t)
    backs = [{}]
    for i in range(1, len(beats)):
        b, bp = beats[i], beats[i - 1]
        prev = sorted(cost.items(), key=lambda kv: kv[1])
        for relax in (False, True):
            if relax:
                # no candidate can follow the previous note (a dragged run, a dense ornament): offer the next
                # grid positions after the earliest previous one, and allow mixing binary/ternary here
                tmin = min(cands[i - 1][kp] for (kp, _), _c in prev)
                cands[i] = [t for t in range(tmin + 1, tmin + 2 * TPB + 1) if t % 3 == 0 or t % 4 == 0]
            new, back = {}, {}
            for k, t in enumerate(cands[i]):
                dev = b - t / TPB
                base = dev ** 2 / sa ** 2 + lam * pos_weight(t)
                ft = family(t)
                for (kp, fam), c0 in prev:
                    tp = cands[i - 1][kp]
                    if tp >= t:
                        continue
                    if t // TPB == tp // TPB:
                        if fam and ft and fam != ft and not relax and not (fixed and (i in fixed or i - 1 in fixed)):
                            continue  # would mix binary and ternary in one beat
                        nf = fam or ft
                    else:
                        nf = ft
                    sig = ss * (1 + max(0.0, (b - bp) - 0.5))  # notes far apart need not keep the same lag
                    c = c0 + (dev - (bp - tp / TPB)) ** 2 / sig ** 2 + base
                    if (t - tp) not in COMMON_IOI and (t - tp) < 96:
                        c += ioi_pen
                    if c < new.get((k, nf), INF):
                        new[(k, nf)] = c
                        back[(k, nf)] = (kp, fam)
            if new:
                break
        cost = new
        backs.append(back)
    state = min(cost, key=cost.get)
    out = []
    for i in range(len(beats) - 1, -1, -1):
        out.append(cands[i][state[0]])
        state = backs[i].get(state) if i > 0 else None
    return out[::-1]


def grids_from_ticks(ticks, n_beats):
    """each beat's grid from the onsets placed in it."""
    grids = [2] * n_beats
    for t in ticks:
        g = t // TPB
        if not (0 <= g < n_beats):
            continue
        r = t % TPB
        need = 2 if r % 12 == 0 else (8 if r % 6 else 4) if r % 3 == 0 else (3 if r % 8 == 0 else 6)
        cur = grids[g]
        fam = lambda S: 2 if S in (3, 6) else 1
        if need in (3, 6) and cur in (4, 8):
            continue  # cannot happen (DP forbids mixing); keep the existing family
        if cur in (3, 6) and need in (4, 8):
            continue
        order = {2: 0, 4: 1, 8: 2, 3: 1, 6: 2}
        if need == 2 or (fam(need) == fam(cur) and order[need] <= order[cur]):
            continue
        grids[g] = need if (cur == 2 or fam(need) == fam(cur)) else cur
    return grids


# ----------------------------------------------------------------------------- quantize
def quantize(notes, grid, P, log):
    mel = sorted([n for n in notes if n["kind"] == "mel"], key=lambda n: n["s"])
    graces = sorted([n for n in notes if n["kind"] == "grace"], key=lambda n: n["s"])
    harm = sorted([n for n in notes if n["kind"] == "harm"], key=lambda n: n["s"])
    B = lambda t: grid.beat_of(t)
    # local lag (beats): deviation from the nearest 8th, median over +-lag_window beats
    devs = [(B(n["s"]), B(n["s"]) - round(B(n["s"]) * 2) / 2) for n in mel]

    def lag_at(b):
        w = sorted(d for x, d in devs if abs(x - b) <= P["lag_window"] and abs(d) < 0.2)
        return w[len(w) // 2] if w else 0.0
    lag = [lag_at(B(n["s"])) for n in mel]
    pos = [B(n["s"]) - l for n, l in zip(mel, lag)]
    log["median_lag_ms"] = round(1000 * sorted(lag)[len(lag) // 2] * grid.beat_len(0)) if lag else 0
    n_beats = int(B(max(n["e"] for n in notes)) + 4)
    if P["quantizer"] == "dp":
        raw_b = [B(n["s"]) for n in mel]
        # the player's off-beat feel: where off-beat 8ths fall relative to the half beat (swing = late,
        # pushing = early), measured on notes away from runs; off-beat notes are corrected by it
        fr = [(b - math.floor(b)) for b in raw_b]
        offs = [f for f in fr if 0.35 < f < 0.7]
        feel = (sorted(offs)[len(offs) // 2] - 0.5) if len(offs) >= 20 else 0.0
        if abs(feel) < P["feel_min"]:
            feel = 0.0
        log["offbeat_feel_beats"] = round(feel, 3)
        corr = [b - feel if abs((b - math.floor(b)) - 0.5 - feel) < 0.15 else b for b in raw_b]
        runs, run_grid = find_runs(mel, pos, P)
        ticks = dp_onsets(corr, P, runs)
        lag = [b - t / TPB for b, t in zip(raw_b, ticks)]  # per-note lag (incl. the feel), used for the ends
        pos = [t / TPB for t in ticks]
        forced = {i: t for i, t in enumerate(ticks)}
        grids = grids_from_ticks(ticks, n_beats)
        for g, S in run_grid.items():
            if 0 <= g < n_beats:
                grids[g] = S
        log["runs_laid_out"] = sum(1 for i in runs if i - 1 not in runs)
        log["beat_grids"] = dict(Counter(grids))
        return finish_events(mel, graces, harm, grid, P, forced, pos, lag, grids, lag_at)
    forced, forced_grid = find_runs(mel, pos, P)
    log["runs_laid_out"] = len({v for v in forced_grid.values()}) and sum(1 for i in forced if i - 1 not in forced)
    fr = {}
    for i, x in enumerate(pos):
        if i not in forced:
            g = math.floor(x + 1 / 12)
            fr.setdefault(g, []).append(x - g)
    grids = choose_grids(fr, n_beats)
    for g, S in forced_grid.items():
        if 0 <= g < n_beats:
            grids[g] = S
    log["beat_grids"] = dict(Counter(grids))
    return finish_events(mel, graces, harm, grid, P, forced, pos, lag, grids, lag_at)


def finish_events(mel, graces, harm, grid, P, forced, pos, lag, grids, lag_at):
    B = lambda t: grid.beat_of(t)
    # melody events
    ev = []
    rep = []
    for i, n in enumerate(mel):
        on = forced[i] if i in forced else qtick(pos[i], grids)
        rep.append((n["s"], pos[i] - on / TPB))
        ev.append(dict(on=on, off=None, ps=[n["p"]], flag=n["flag"], gr=[], vel=n["vel"], src=n, lag=lag[i]))
    # collisions: same tick -> keep the longer, the other becomes a grace
    ev2 = []
    for e in ev:
        if ev2 and ev2[-1]["on"] == e["on"]:
            a = ev2[-1]
            if a["ps"] == e["ps"]:
                continue
            short, long_ = (a, e) if (a["src"]["e"] - a["src"]["s"]) < (e["src"]["e"] - e["src"]["s"]) else (e, a)
            long_["gr"] = [short["ps"][0]] + long_["gr"]
            long_["flag"] = long_["flag"] or "!"
            ev2[-1] = long_
            continue
        ev2.append(e)
    ev = ev2
    # graces -> the next melody event
    for g in graces:
        nxt = [e for e in ev if e["src"]["s"] >= g["e"] - 0.03]
        if nxt and nxt[0]["src"]["s"] - g["e"] < 0.08:
            nxt[0]["gr"].append(g["p"])
    # ends
    for i, e in enumerate(ev):
        n = e["src"]
        nxt = ev[i + 1] if i + 1 < len(ev) else None
        gap = nxt["src"]["s"] - n["e"] if nxt else 9
        if nxt and gap < P["legato_gap"]:
            off = nxt["on"]
        else:
            off = qtick(B(n["e"]) - e["lag"], grids)
            if nxt:
                off = min(off, nxt["on"])
                if 0 < nxt["on"] - off < P["min_rest"]:
                    off = nxt["on"]
        if off <= e["on"]:
            off = e["on"] + TPB // grids[min(e["on"] // TPB, len(grids) - 1)]
            if nxt:
                off = min(off, nxt["on"])
        e["off"] = off
    # second voice
    v2 = []
    for h in harm:
        l = lag_at(B(h["s"]))
        on, off = qtick(B(h["s"]) - l, grids), qtick(B(h["e"]) - l, grids)
        host = [e for e in ev if abs(e["on"] - on) <= 6 and abs(e["off"] - off) <= TPB
                and P["chord_min"] <= max(e["ps"]) - h["p"] <= P["chord_max"]]
        if host:
            if h["p"] not in host[0]["ps"]:
                host[0]["ps"].append(h["p"])
            continue
        if off - on >= 12:
            v2.append(dict(on=on, off=off, ps=[h["p"]], flag=h["flag"], gr=[], vel=h["vel"]))
    v2.sort(key=lambda e: e["on"])
    v2m = []
    for e in v2:
        if v2m and e["on"] < v2m[-1]["off"]:
            if e["on"] == v2m[-1]["on"] and e["off"] == v2m[-1]["off"]:
                v2m[-1]["ps"] = sorted(set(v2m[-1]["ps"] + e["ps"]))
                continue
            v2m[-1]["off"] = e["on"]
        v2m.append(e)
    # a beat whose grid was set by a laid-out run (triplets) can still hold DP onsets from the other
    # family (straight 16ths): snap every tick to its beat's grid so all lengths stay notatable
    v2m = [e for e in v2m if e["off"] - e["on"] >= 6]
    return snap_to_grids(ev, grids), snap_to_grids(v2m, grids), grids, rep


def snap_to_grids(events, grids):
    def snap(t):
        if t % TPB == 0:
            return t
        g = t // TPB
        st = TPB // grids[min(g, len(grids) - 1)]
        return g * TPB + min(TPB, int(round((t - g * TPB) / st)) * st)
    out = []
    for e in events:
        e["on"], e["off"] = snap(e["on"]), snap(e["off"])
        if out and e["on"] < out[-1]["off"]:
            out[-1]["off"] = e["on"]
            if out[-1]["off"] <= out[-1]["on"]:
                out.pop()
        if e["off"] > e["on"]:
            out.append(e)
    return out


def dur_tok(x, y, bar_start):
    tok = DUR_TOK.get(y - x)
    if tok is None:
        raise ValueError(f"cannot notate a length of {y - x} ticks at tick {x} (bar starting at tick {bar_start}); "
                         f"please report this with the song's draft log")
    return tok


def voice_tokens(events, lo, hi, grids, bar_start, beats):
    toks, t = [], lo
    for e in events:
        on, off = e["on"], e["off"]
        if off <= lo or on >= hi:
            continue
        a, b = max(on, lo), min(off, hi)
        if a > t:
            toks += [f"{dur_tok(x, y, bar_start)}:r" for x, y in split(t, a, grids, bar_start, beats)]
        if on >= lo:
            toks += [f"g:{pname(g)}" for g in e["gr"]]
        pieces = split(a, b, grids, bar_start, beats)
        what = "+".join(pname(p) for p in sorted(e["ps"]))
        for k, (x, y) in enumerate(pieces):
            tie = "~" if (k < len(pieces) - 1 or b < off or (e.get("tie") and b == off)) else ""
            toks.append(f"{dur_tok(x, y, bar_start)}:{what}{tie}{e['flag'] if k == 0 and on >= lo else ''}")
        t = b
    if t < hi:
        toks += [f"{dur_tok(x, y, bar_start)}:r" for x, y in split(t, hi, grids, bar_start, beats)]
    return toks


# ----------------------------------------------------------------------------- MIDI
def midi_tempo_track(grid, tpq=480):
    """MIDI bar 1 = lead-in up to bar 1 (meter beats), then one MIDI beat per grid beat."""
    tr = mido.MidiTrack()
    tr.append(mido.MetaMessage("time_signature", numerator=grid.meter, denominator=4, time=0))
    lead = max(grid.bar_time(1), 0.004)  # a song that starts right at 0 s still needs a valid lead-in tempo
    tr.append(mido.MetaMessage("set_tempo", tempo=max(1, int(round(lead / grid.meter * 1e6))), time=0))
    b1 = grid.bar_start_beat(1)
    now = 0
    for k in range(b1, len(grid.bt) - 1):
        tick = (grid.meter + (k - b1)) * tpq
        tr.append(mido.MetaMessage("set_tempo", tempo=int(round((grid.bt[k + 1] - grid.bt[k]) * 1e6)), time=tick - now))
        now = tick
    return tr


def sec_to_tick(grid, t, tpq=480):
    lead = max(grid.bar_time(1), 0.004)
    if t < lead:
        return max(0, int(round(t / lead * grid.meter * tpq)))
    b = grid.beat_of(t) - grid.bar_start_beat(1)
    return int(round((grid.meter + b) * tpq))


def write_midi(path, grid, tracks, program):
    """tracks: list of (name, [(start_s, end_s, pitch, vel)])"""
    mf = mido.MidiFile(ticks_per_beat=480)
    mf.tracks.append(midi_tempo_track(grid))
    for ch, (name, notes) in enumerate(tracks):
        tr = mido.MidiTrack()
        tr.append(mido.MetaMessage("track_name", name=name, time=0))
        tr.append(mido.Message("program_change", channel=ch, program=program, time=0))
        evs = []
        for s, e, p, v in notes:
            a = sec_to_tick(grid, s)
            b = max(sec_to_tick(grid, e), a + 1)
            evs += [(a, 1, mido.Message("note_on", channel=ch, note=p, velocity=int(v))),
                    (b, 0, mido.Message("note_off", channel=ch, note=p, velocity=0))]
        evs.sort(key=lambda x: (x[0], x[1]))
        now = 0
        for tk, _, m in evs:
            m.time = tk - now
            now = tk
            tr.append(m)
        mf.tracks.append(tr)
    mf.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--version", default="v4")
    ap.add_argument("--set", action="append", default=[], help="override a score parameter: key=value")
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    P = dict(P0, **cfg.get("score", {}))
    for kv in a.set:
        k, v = kv.split("=", 1)
        P[k] = type(P0[k])(v) if k in P0 else v
    wd = Path(cfg["work_dir"])
    od = Path(cfg["out_dir"]) / a.version
    od.mkdir(parents=True, exist_ok=True)
    notes = json.load(open(wd / "notes.json"))["notes"]
    log = {}
    v1, v2, grids, rep = quantize(notes, grid, P, log)
    lines = [f"# {cfg.get('title', '')} — {a.version}; quantized by stem2score/score.py"]
    for m in range(0 if grid.pickup else 1, grid.bars + 1):
        lo = grid.bar_start_beat(m) * TPB
        beats = grid.measure_beats(m)
        hi = lo + beats * TPB
        lines.append(f"m{m}: " + " ".join(voice_tokens(v1, lo, hi, grids, lo, beats)))
        if any(e["on"] < hi and e["off"] > lo for e in v2):
            lines.append(f"m{m}v2: " + " ".join(voice_tokens(v2, lo, hi, grids, lo, beats)))
    (od / "score.txt").write_text("\n".join(lines) + "\n")
    prog = cfg.get("instrument", {}).get("gm_program", 0)
    T = lambda tick: grid.time_of(tick / TPB)
    write_midi(od / "quantized.mid", grid, [("voice 1", [(T(e["on"]), T(e["off"]), p, e["vel"]) for e in v1 for p in e["ps"]]),
                                           ("voice 2", [(T(e["on"]), T(e["off"]), p, e["vel"]) for e in v2 for p in e["ps"]])], prog)
    write_midi(od / "raw.mid", grid, [("melody", [(n["s"], n["e"], n["p"], n["vel"]) for n in notes if n["kind"] == "mel"]),
                                     ("graces", [(n["s"], n["e"], n["p"], n["vel"]) for n in notes if n["kind"] == "grace"]),
                                     ("second voice", [(n["s"], n["e"], n["p"], n["vel"]) for n in notes if n["kind"] == "harm"])], prog)
    with open(od / "quant_report.tsv", "w") as fh:
        fh.write("time_s\tbar\tresidual_beats\n")
        for t, r in rep:
            fh.write(f"{t:.3f}\t{grid.bar_of_beat(grid.beat_of(t))}\t{r:+.3f}\n")
    from .notation import txt_to_musicxml
    txt_to_musicxml(od / "score.txt", od / "score.musicxml", cfg, grid)
    print(json.dumps(log))
    print("wrote", od)


if __name__ == "__main__":
    main()
