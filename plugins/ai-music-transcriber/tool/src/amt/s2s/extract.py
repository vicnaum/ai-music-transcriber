"""Stage 2: notes from the cached analysis — melody (with graces and volumes) + a second voice.

Every decision is taken from evidence in the audio, at the detectors' full 10 ms resolution:
  pitch     CREPE f0, corrected for the recording's overall tuning offset; flickers < 30 ms ignored
  new note  the rounded pitch changes AND the new pitch is centred on its semitone (|dev| <= 0.3 st)
            or a note detector (tsumugi) has an attack there. A drift without an attack (a fading
            note sagging flat, a reverb tail) is not a new note.
  re-attack the loudness at the note's own pitch dips >= dip_db and rises again, or tsumugi has a
            same-pitch attack with a smaller dip
  end       where the loudness at the note's pitch has fallen end_db below its peak, or the pitch
            is lost for > 60 ms (gives real rests / phrase breaks)
  onset     sharpened to tsumugi's same-pitch onset (within -80..+50 ms), else to the steepest
            loudness rise near CREPE's onset (CREPE reacts late)
  fills     tsumugi notes where CREPE has nothing, if the stem's loudness at that pitch supports them
  junk      notes far quieter than the surrounding melody, or outside the instrument's range
  grace     a short note (< grace_max) running straight into a note >= 2x longer, a step or two away
  volume    MIDI velocity from the note's peak loudness relative to the song's typical melody level
Second voice: notes that >= 2 of {tsumugi, tsumugi-other, MuScriptor, basic-pitch} agree on, in
the configured interval range below the melody, supported by the stem, with their start/end
snapped to the melody note they sound with.

usage: python -m stem2score.extract SONG.json      -> work_dir/notes.json
"""
import json
import sys
from pathlib import Path

import numpy as np

from .grid import load_song

DEFAULTS = dict(conf=0.5, min_seg=0.03, centred=0.30, bridge_gap=0.08, dip_db=10.0, rise_db=5.0, trem_margin_db=8.0, tsu_dip_db=0.0,
                end_db=30.0, end_hold=0.15, unvoiced_end=0.06, grace_max=0.12, junk_db=15.0, floor_db=18.0, ghost_db=10.0, fill_db=10.0, harm_min_dur=0.2,
                harm_support_db=12.0, harm_votes=3)


# ----------------------------------------------------------------------------- loading
def load_notes(path):
    path = str(path)
    if not Path(path).exists():  # an optional voter that could not run
        return []
    if path.endswith(".csv"):
        rows = [l.split(",") for l in open(path, encoding="utf-8").read().splitlines()[1:] if l.strip()]
        return sorted((float(r[0]), float(r[1]), int(r[2])) for r in rows)
    import pretty_midi
    m = pretty_midi.PrettyMIDI(path)
    return sorted((n.start, n.end, n.pitch) for i in m.instruments if not i.is_drum for n in i.notes)


class Loud:
    """loudness (dB) of each MIDI pitch over time, from the cached CQT (3 bins / semitone)."""

    def __init__(self, npz):
        d = np.load(npz)
        self.C = d["cqt_db"].astype(np.float32)
        self.rms = d["rms_db"].astype(np.float32)
        self.hop = float(d["hop"])
        self.m0 = int(d["midi0"])
        self.top = self.C.max(axis=0)

    def idx(self, t):
        return int(np.clip(round(t / self.hop), 0, self.C.shape[1] - 1))

    def curve(self, p, t0, t1):
        b = (p - self.m0) * 3
        i0, i1 = self.idx(t0), max(self.idx(t1), self.idx(t0) + 1)
        if not (1 <= b < self.C.shape[0] - 1):
            return np.full(i1 - i0, -120.0)
        return self.C[b - 1:b + 2, i0:i1].max(axis=0)

    def at(self, p, t):
        return float(self.curve(p, t, t + self.hop)[0])


# ----------------------------------------------------------------------------- melody
def pitch_frames(f0npz, P):
    d = np.load(f0npz)
    t, hz, conf = d["t"], d["crepe_f0"], d["crepe_conf"]
    m = np.where((conf > P["conf"]) & (hz > 0), 69 + 12 * np.log2(np.nan_to_num(hz, nan=1.0) / 440), np.nan)
    ok = ~np.isnan(m)
    tune = float(np.median(((m[ok] + 0.5) % 1) - 0.5)) if ok.any() else 0.0  # tuning offset in semitones
    return t, m - tune, tune


def segments(t, m, P):
    """runs of equal rounded pitch; flickers shorter than min_seg absorbed."""
    hop = t[1] - t[0]
    r = np.where(np.isnan(m), -1, np.round(m)).astype(int)
    segs = []
    i = 0
    while i < len(r):
        if r[i] < 0:
            i += 1
            continue
        j = i
        while j + 1 < len(r) and r[j + 1] == r[i]:
            j += 1
        segs.append([i, j + 1, int(r[i])])
        i = j + 1
    minf = max(1, int(round(P["min_seg"] / hop)))
    changed = True
    while changed:
        changed = False
        out = []
        for k, s in enumerate(segs):
            if s[1] - s[0] >= minf:
                out.append(s)
                continue
            prev = out[-1] if out and out[-1][1] == s[0] else None
            nxt = segs[k + 1] if k + 1 < len(segs) and segs[k + 1][0] == s[1] else None
            if prev is not None:
                prev[1] = s[1]
                changed = True
            elif nxt is not None:
                nxt[0] = s[0]
                changed = True
            else:
                changed = True  # isolated flicker: dropped
        merged = []
        for s in out:
            if merged and merged[-1][2] == s[2] and merged[-1][1] == s[0]:
                merged[-1][1] = s[1]
            else:
                merged.append(s)
        segs = merged
    return segs


def decay_end(n, loud, P):
    """end the note where the loudness at its pitch has fallen end_db below its peak for end_hold
    (a held accordion note fades a lot without being released: only near-silence ends it)."""
    L = loud.curve(n[2], n[0], n[1])
    if len(L) < 8:
        return 0
    pk = L[:max(8, len(L) // 2)].max()
    below = L < pk - P["end_db"]
    k0 = max(4, int(0.04 / loud.hop))
    w = max(3, int(P["end_hold"] / loud.hop))
    for k in range(k0, len(L) - w):
        if below[k:k + w].all():
            n[1] = n[0] + k * loud.hop
            return 1
    return 0


def melody(t, m, loud, tsu, P, log):
    hop = t[1] - t[0]
    segs = segments(t, m, P)
    tsu_on = {}
    for s, e, p in tsu:
        tsu_on.setdefault(p, []).append(s)

    def tsu_attack(p, time, lo=-0.08, hi=0.06):
        c = [x for x in tsu_on.get(p, []) if lo <= x - time <= hi]
        return min(c, key=lambda x: abs(x - time)) if c else None

    # 1. pitch changes without an attack are not new notes
    notes = []
    sag = 0
    for s in segs:
        dev = float(np.nanmedian(m[s[0]:s[1]] - s[2]))
        if notes and notes[-1][1] >= s[0] - 2 and abs(notes[-1][2] - s[2]) <= 2:
            prev = notes[-1]
            centred = abs(dev) <= P["centred"]
            attacked = tsu_attack(s[2], t[s[0]]) is not None
            if not centred and not attacked:
                prev[1] = s[1]  # drift / sag / tail: still the previous note
                sag += 1
                continue
        notes.append([s[0], s[1], s[2]])
    log["pitch_drifts_absorbed"] = sag
    # 2. bridge short unvoiced gaps between same-pitch notes (re-attacks are found in step 3)
    br = []
    for n in notes:
        if br and br[-1][2] == n[2] and (n[0] - br[-1][1]) * hop < P["bridge_gap"]:
            br[-1][1] = n[1]
        else:
            br.append(n)
    notes = [[t[a], t[min(b, len(t) - 1)] + hop * (b >= len(t)), p] for a, b, p in br]
    log["_notes_before_reattack"] = len(notes)
    # 3. re-attacks at the note's own pitch: a tsumugi same-pitch attack inside the note, or a deep
    #    loudness dip that rises again (tremolo / bellows wobble stays well under dip_db)
    out = []
    nre = 0
    per_note = []
    for s, e, p in notes:
        L = loud.curve(p, s, e)
        peak = L.max() if len(L) else 0
        # all local dips with their depth (vs the max in the 300 ms before) and recovery
        dips = []
        for k in range(6, len(L) - 6):
            if L[k] == L[max(0, k - 3):k + 4].min():
                pre = L[max(0, k - 30):k + 1].max()
                post = L[k:k + 20].max()
                if pre >= peak - 8 and post >= pre - P["rise_db"]:
                    dips.append((k, pre - L[k]))
        per_note.append((L, dips))
    # the instrument's tremolo / bellows wobble: typical dip depth, per note when it has enough dips,
    # else the song-wide value. A re-attack must be clearly deeper than that.
    trems = [float(np.median([d for _, d in dips])) for _, dips in per_note if len(dips) >= 3]
    song_trem = float(np.median(trems)) if trems else 0.0
    log["tremolo_depth_db"] = round(song_trem, 1)
    for (s, e, p), (L, dips) in zip(notes, per_note):
        cuts = sorted(x for x in tsu_on.get(p, []) if s + 0.1 < x < e - 0.06)
        log["_cuts_tsu"] = log.get("_cuts_tsu", 0) + len(cuts)
        trem = float(np.median([d for _, d in dips])) if len(dips) >= 3 else song_trem
        need = max(P["dip_db"], max(trem, song_trem) + P["trem_margin_db"])
        last = -99
        for k, d in dips:
            tt = s + k * loud.hop
            if d >= need and 0.08 < tt - s and e - tt > 0.06 and k - last > 10 \
                    and not any(abs(c - tt) < 0.12 for c in cuts):
                cuts.append(s + (k + int(np.argmax(np.diff(L[k:k + 16])))) * loud.hop)
                log["_cuts_dip"] = log.get("_cuts_dip", 0) + 1
                last = k
        cuts = sorted(cuts)
        cuts = [c for i, c in enumerate(cuts) if i == 0 or c - cuts[i - 1] > 0.08]
        bnd = [s] + cuts + [e]
        out += [[x, y, p] for x, y in zip(bnd[:-1], bnd[1:]) if y - x > 0.02]
        nre += len(cuts)
    log["reattacks_split"] = nre
    # 4. note ends from loudness decay
    ended = sum(decay_end(n, loud, P) for n in out)
    log["ends_from_decay"] = ended
    # 5. sharpen onsets (CREPE reacts late). If the sharpened onset swallows a short note just before
    #    it (a scoop CREPE saw at the start of the attack), that scoop is part of this note's attack.
    sharp, scoops = 0, 0
    out.sort()
    res = []
    for n in out:
        ta = tsu_attack(n[2], n[0])
        new_on = n[0]
        if ta is not None:
            new_on = ta
            sharp += 1
        else:
            L = loud.curve(n[2], n[0] - 0.06, n[0] + 0.04)
            if len(L) > 3:
                k = int(np.argmax(np.diff(L)))
                if np.diff(L)[k] > 1.0:
                    new_on = n[0] - 0.06 + (k + 1) * loud.hop
        while res and new_on < res[-1][0] + 0.02 and res[-1][1] - res[-1][0] < 0.12:
            res.pop()  # swallowed scoop
            scoops += 1
        if res and new_on < res[-1][0] + 0.02:
            new_on = max(n[0], res[-1][0] + 0.02)
        n[0] = new_on
        if res and res[-1][1] > n[0]:
            res[-1][1] = n[0]
        res.append(n)
    log["onsets_from_tsumugi"] = sharp
    log["attack_scoops_absorbed"] = scoops
    out = res
    return [n for n in out if n[1] - n[0] >= 0.02]


def fills(mel, tsu, loud, P, log):
    """tsumugi notes where the melody has nothing (CREPE unvoiced or too fast)."""
    add = []
    ref = np.median([loud.curve(p, s, e).max() for s, e, p in mel]) if mel else 0
    for s, e, p in tsu:
        if e - s < 0.04 or any(min(e, x[1]) - max(s, x[0]) > 0.4 * (e - s) for x in mel):
            continue
        if any(x[0] < e and x[1] > s and (x[2] - p) in (12, 19, 24, -12) for x in mel):
            continue
        if loud.curve(p, s, e).max() < ref - P["fill_db"]:
            continue
        add.append([s, e, p])
    log["tsumugi_fills"] = len(add)
    out = sorted(mel + add)
    for a, b in zip(out, out[1:]):
        if a[1] > b[0]:
            a[1] = b[0]
    return [n for n in out if n[1] - n[0] >= 0.02]


def finish(mel, loud, cfg, P, voters, log, sharp_voters=()):
    inst = cfg.get("instrument", {})
    lo, hi = inst.get("lowest", 0), inst.get("highest", 127)
    peaks = np.array([loud.curve(p, s, min(e, s + 1.0)).max() for s, e, p in mel])  # loudest point of the note
    ref = np.median(peaks)
    keep, junk = [], 0
    for k, ((s, e, p), pk) in enumerate(zip(mel, peaks)):
        local = np.median(peaks[max(0, k - 8):k + 9])
        sharp_ok = any(v[2] == p and v[0] < e and v[1] > s for v in sharp_voters)
        # an echo: unseen by tsumugi, same pitch as a note that just ended, and clearly quieter (reverb)
        echo = not sharp_ok and any(mel[j][2] == p and 0 <= s - mel[j][1] < 1.0 and pk < peaks[j] - 6
                                    for j in range(max(0, k - 4), k))
        if not (lo <= p <= hi) or (pk < local - P["junk_db"] and e - s < 0.5) or pk < ref - P["floor_db"] \
                or (pk < local - P["ghost_db"] and not sharp_ok) or echo:  # quiet and unseen by tsumugi: reverb / harmonics
            junk += 1
            continue
        vel = int(np.clip(70 + 2.5 * (pk - ref), 25, 120))
        confirmed = any(abs(v[0] - s) < 0.12 and v[2] == p for vs in voters for v in vs)
        keep.append(dict(s=round(s, 4), e=round(e, 4), p=p, vel=vel, kind="mel", flag="" if confirmed else "!"))
    log["junk_dropped"] = junk
    # graces: a group of 1..3 short notes running straight into a note >= 2x longer than the longest
    # of them (4+ short notes in a row are a run, left to the quantizer)
    ng = 0
    k = 0
    while k < len(keep):
        j = k
        while j < len(keep) and keep[j]["e"] - keep[j]["s"] < P["grace_max"] and \
                (j == k or keep[j]["s"] - keep[j - 1]["e"] < 0.03):
            j += 1
        if 1 <= j - k <= 3 and j < len(keep) and keep[j]["s"] - keep[j - 1]["e"] < 0.03:
            longest = max(keep[i]["e"] - keep[i]["s"] for i in range(k, j))
            target = keep[j]
            if target["e"] - target["s"] >= 2 * longest and all(abs(keep[i]["p"] - target["p"]) <= 5 for i in range(k, j)) \
                    and (k == 0 or keep[k]["s"] - keep[k - 1]["e"] >= 0.03 or keep[k - 1]["e"] - keep[k - 1]["s"] >= P["grace_max"]) \
                    and not (k > 0 and keep[k - 1]["e"] - keep[k - 1]["s"] < 0.25 and keep[k]["s"] - keep[k - 1]["s"] < 0.25):
                # (a group that continues a fast passage is the end of a run, not graces)
                for i in range(k, j):
                    keep[i]["kind"] = "grace"
                    ng += 1
        k = max(j, k + 1)
    log["graces"] = ng
    return keep


# ----------------------------------------------------------------------------- two-voice passages
def consensus_notes(pools, lo, hi, min_dur):
    """notes that >= 2 sources agree on (same pitch, >= 50 % overlap of the shorter); timing from
    tsumugi when it is one of them (sharpest onsets), else the median."""
    allc = [(s, e, p, src) for src, ns in pools.items() for s, e, p in ns if e - s >= min_dur and lo <= p <= hi]
    allc.sort()
    used, out = set(), []
    for i, (s, e, p, src) in enumerate(allc):
        if i in used:
            continue
        grp = [(j, c) for j, c in enumerate(allc) if j not in used and c[2] == p and
               min(e, c[1]) - max(s, c[0]) > 0.5 * min(e - s, c[1] - c[0])]
        srcs = {c[3] for _, c in grp}
        if len(srcs) < 2:
            continue
        used.update(j for j, _ in grp)
        ts = [c for _, c in grp if c[3] == "tsu"]
        cr = [c for _, c in grp if c[3] == "crepe"]
        ss = ts[0][0] if ts else float(np.median([c[0] for _, c in grp]))  # tsumugi: sharpest onsets
        ee = ts[0][1] if ts else float(np.median([c[1] for _, c in grp]))  # (CREPE's end may belong to the other voice)
        out.append([ss, ee, p, len(srcs)])
    return sorted(out)


def two_voice(mel, pools, cfg, P, log):
    """Where the detectors agree that two voices sound together (a 3rd..6th apart), take both voices
    from the consensus: the upper one is the melody, the lower one voice 2. CREPE follows either
    voice there, so its notes inside such passages are replaced."""
    inst, h = cfg.get("instrument", {}), cfg.get("harmony", {})
    lo_i, hi_i = h.get("min_interval", 3), h.get("max_interval", 9)
    pools = dict(pools, crepe=[tuple(n) for n in mel])
    C = consensus_notes(pools, inst.get("lowest", 0), inst.get("highest", 127), P["harm_min_dur"])
    pairs = []
    for u in C:
        for d in C:
            if lo_i <= u[2] - d[2] <= hi_i and min(u[1], d[1]) - max(u[0], d[0]) > 0.5 * min(u[1] - u[0], d[1] - d[0]):
                pairs.append((u, d))
    spans = sorted([min(u[0], d[0]), max(u[1], d[1])] for u, d in pairs)
    regions = []
    for a, b in spans:
        if regions and a < regions[-1][1] + 0.3:
            regions[-1][1] = max(regions[-1][1], b)
        else:
            regions.append([a, b])
    new_mel, harm = [], []
    lowers = {id(d) for _, d in pairs}
    upper_ids = {id(u) for u, _ in pairs}
    region_c = [c for c in C if any(a - 0.05 <= c[0] < b - 0.15 for a, b in regions)]
    def clashes(n):
        ov = [c for c in region_c if min(n[1], c[1]) - max(n[0], c[0]) > 0.3 * min(n[1] - n[0], c[1] - c[0])]
        # a consensus note competing for the top line (not a pure lower voice, pitch >= this - 2),
        # or this note sitting on a lower-voice pitch
        return [c for c in ov if not (c[2] == n[2] and id(c) not in lowers) and  # same note = confirmation
                (((id(c) not in lowers or id(c) in upper_ids) and c[2] >= n[2] - 2) or (id(c) in lowers and c[2] == n[2]))]
    skip = set()
    for n in mel:
        if not any(n[0] < b and n[1] > a for a, b in regions):
            new_mel.append(n)
            continue
        same = [c for c in region_c if c[2] == n[2] and id(c) not in lowers and
                min(n[1], c[1]) - max(n[0], c[0]) > 0.3 * min(n[1] - n[0], c[1] - c[0])]
        if any(id(c) in upper_ids for c in same):
            continue  # the paired consensus note replaces CREPE's copy of it
        skip.update(id(c) for c in same)  # CREPE's note stands for that consensus note
        cl = clashes(n)
        if not cl:
            new_mel.append(n)  # nothing in the two-voice passage competes with it: CREPE's note stays
            continue
        first = min(c[0] for c in cl)
        if first - n[0] > 0.1:
            new_mel.append([n[0], first, n[2]])  # keep the part before the competing voices start
    for c in region_c:
        if id(c) in skip:
            continue
        if id(c) in lowers and id(c) not in upper_ids:
            harm.append([c[0], c[1], c[2], "" if c[3] >= 3 else "!"])
        elif id(c) in upper_ids or not any(c[2] < u[2] for u in C if u[0] < c[1] and u[1] > c[0] and id(u) in upper_ids):
            new_mel.append([c[0], c[1], c[2]])
    new_mel.sort()
    clean = []
    for n in new_mel:  # monophonic melody: overlapping notes keep the higher one's start
        if clean and n[0] < clean[-1][1]:
            if n[0] - clean[-1][0] < 0.05:
                if n[2] > clean[-1][2]:
                    clean[-1] = n
                continue
            clean[-1][1] = n[0]
        clean.append(list(n))
    log["two_voice_passages"] = len(regions)
    log["two_voice_lower_notes"] = len(harm)
    return clean, harm, regions


# ----------------------------------------------------------------------------- second voice
def second_voice(mel, pools, loud, cfg, P, log, duo_harm=(), duo_regions=()):
    hcfg = cfg.get("harmony", {})
    lo_i, hi_i, maxv = hcfg.get("min_interval", 3), hcfg.get("max_interval", 9), hcfg.get("max_voices", 2)
    lowest = cfg.get("instrument", {}).get("lowest", 0)
    M = [n for n in mel if n["kind"] == "mel"]
    cands = []
    for src, ns in pools.items():
        stab = {}
        for s, e, p in ns:
            stab.setdefault(round(s, 2), []).append(p)
        for s, e, p in ns:
            if e - s < P["harm_min_dur"] or p < lowest:
                continue
            if len([q for q in ns if abs(q[0] - s) < 0.04]) >= 3:
                continue  # part of a 3+ note stab: left hand
            ov = [x for x in M if x["s"] < e and x["e"] > s and min(e, x["e"]) - max(s, x["s"]) > 0.3 * (e - s)]
            if not ov:
                continue
            top = max(x["p"] for x in ov)
            if not (lo_i <= top - p <= hi_i):
                continue
            if any(x["p"] == p for x in M if 0 <= s - x["e"] < 0.2):
                continue  # tail of a melody note
            cands.append((s, e, p, src))
    harm, used = [], set()
    for i, (s, e, p, src) in enumerate(cands):
        if i in used:
            continue
        grp = [(j, c) for j, c in enumerate(cands) if c[2] == p and min(e, c[1]) - max(s, c[0]) > 0.5 * min(e - s, c[1] - c[0])]
        if len({c[3] for _, c in grp}) < P["harm_votes"]:
            continue  # outside confirmed two-voice passages a second voice needs strong agreement
        used.update(j for j, _ in grp)
        ss, ee = float(np.median([c[0] for _, c in grp])), float(np.median([c[1] for _, c in grp]))
        mtop = max((x for x in M if x["s"] < ee and x["e"] > ss), key=lambda x: min(ee, x["e"]) - max(ss, x["s"]))
        if np.median(loud.curve(p, ss, ee)) < np.median(loud.curve(mtop["p"], ss, ee)) - P["harm_support_db"]:
            continue
        # sync to the melody: attack with the melody note it sounds with, end with it if close
        att = [x for x in M if abs(x["s"] - ss) < 0.1]
        if att:
            ss = min(att, key=lambda x: abs(x["s"] - ss))["s"]
        end = [x for x in M if abs(x["e"] - ee) < 0.15]
        if end:
            ee = min(end, key=lambda x: abs(x["e"] - ee))["e"]
        harm.append(dict(s=round(ss, 4), e=round(ee, 4), p=p, vel=mtop["vel"] - 8, kind="harm",
                         flag="" if len({c[3] for _, c in grp}) >= 3 else "!"))
    harm = [h for h in harm if not any(a - 0.05 <= h["s"] < b for a, b in duo_regions)]
    for s0, e0, p0, fl in duo_harm:
        if fl:  # found by only 2 sources
            continue
        ss, ee = s0, e0
        over = [x for x in M if x["s"] < ee and x["e"] > ss and min(ee, x["e"]) - max(ss, x["s"]) > 0.5 * (ee - ss)]
        if not over or not (lo_i <= max(x["p"] for x in over) - p0 <= hi_i):
            continue  # its upper partner is gone, or the interval is off: not a second voice
        att = [x for x in M if abs(x["s"] - ss) < 0.1]
        if att:
            ss = min(att, key=lambda x: abs(x["s"] - ss))["s"]
        end = [x for x in M if abs(x["e"] - ee) < 0.15]
        if end:
            ee = min(end, key=lambda x: abs(x["e"] - ee))["e"]
        harm.append(dict(s=round(ss, 4), e=round(ee, 4), p=p0, vel=70, kind="harm", flag=fl))
    harm.sort(key=lambda h: h["s"])
    harm = [h for h in harm if sum(1 for g in harm if g["s"] < h["e"] and g["e"] > h["s"]) <= maxv - 1 + 1]
    log["second_voice_notes"] = len(harm)
    return harm


def main(song):
    cfg, grid = load_song(song)
    P = dict(DEFAULTS, **cfg.get("extract", {}))
    wd = Path(cfg["work_dir"])
    log = {}
    t, m, tune = pitch_frames(wd / "crepe_f0.npz", P)
    log["tuning_offset_cents"] = round(tune * 100)
    loud = Loud(wd / "cqt.npz")
    tsu = load_notes(wd / "tsu.mid")
    tsu_top = [n for n in tsu if sum(1 for x in tsu if abs(x[0] - n[0]) < 0.04) < 3]
    mel = melody(t, m, loud, tsu_top, P, log)
    mel = fills(mel, tsu_top, loud, P, log)
    pools = {"tsu": tsu, "tsu_other": load_notes(wd / "tsu_other.mid"), "bp": load_notes(wd / "basic_pitch.csv")}
    if (wd / "muscriptor.mid").exists():
        pools["msc"] = load_notes(wd / "muscriptor.mid")
    mel, duo_harm, duo_regions = two_voice(mel, pools, cfg, P, log)
    log["ends_from_decay_after_duo"] = sum(decay_end(n, loud, P) for n in mel)
    mel = finish(mel, loud, cfg, P, list(pools.values()), log, [n for k in ('tsu', 'tsu_other') for n in pools[k]])
    harm = second_voice(mel, pools, loud, cfg, P, log, duo_harm, duo_regions)
    json.dump({"notes": mel + harm, "log": log, "params": P}, open(wd / "notes.json", "w", encoding="utf-8"), indent=0)
    print(json.dumps(log))
    print("wrote", wd / "notes.json", len(mel), "melody/grace notes,", len(harm), "second-voice notes")


if __name__ == "__main__":
    main(sys.argv[1])
