"""The song workflow, one command per step. A song is a folder (default: ~/Music/AI-transcriber/<name>):

    song.json          title, instrument, key, beat grid, paths (relative to the folder)
    input/             the recording as given ("plus": the player's part is in it)
    stems/             part.flac + backing.flac (separated), mp3 copies to listen to
    grid/              beats from the backing (tempo-map), click-track check, report
    chords/            the backing transcribed, chords per bar
    work/              detector caches (CREPE, tsumugi, basic-pitch, CQT, notes.json)
    draft/auto/        the automatic score (stem2score)
    refs/              reference scores (.mxl/.musicxml/.pdf) and their LilyPond/text versions
    ai/                the AI transcriber's folder: BRIEF.md, inputs, its LilyPond score and NOTES.md
    score/             the final score: MusicXML + MuseScore file (+ hidden-tempo "feel" version), PDF
    video/             play-along song folder and the videos (minus, plus) + printable PDF
"""
import json
import math
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path

import numpy as np

from . import engines, tools
from .paths import songs_dir
from .s2s.grid import Grid, load_config

LY_MIDI = {  # GM program -> LilyPond midiInstrument name
    21: "accordion", 0: "acoustic grand", 24: "acoustic guitar (nylon)", 40: "violin", 73: "flute",
    65: "alto sax", 56: "trumpet", 71: "clarinet", 52: "choir aahs", 19: "church organ",
}
INSTRUMENTS = {  # name -> GM program, typical written range of the melody hand (MIDI)
    "accordion": (21, 55, 98), "bayan": (21, 55, 98), "piano": (0, 48, 100), "guitar": (24, 40, 88),
    "violin": (40, 55, 103), "flute": (73, 60, 98), "saxophone": (65, 49, 89), "trumpet": (56, 54, 86),
    "clarinet": (71, 50, 94), "voice": (52, 48, 84), "organ": (19, 48, 96),
}


# --- small helpers -----------------------------------------------------------------------------
def slugify(s):
    tr = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                  "a b v g d e e zh z i y k l m n o p r s t u f h ts ch sh sch - y - e yu ya".split()))
    s = "".join(tr.get(c, c) for c in s.lower())
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    if s in WINDOWS_RESERVED:  # Windows cannot create a folder or file named like a device
        s = "song-" + s
    return s or "song"


WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"{d}{i}" for d in ("com", "lpt") for i in range(10)}


def load_mono(path, sr=11025):
    """Any audio file -> mono float32 at SR, decoded by ffmpeg (librosa/soundfile cannot read AAC/M4A)."""
    import subprocess
    r = subprocess.run([str(tools.require("ffmpeg")), "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"], capture_output=True)
    if r.returncode:
        raise SystemExit(f"could not decode {Path(path).name}: {r.stderr.decode('utf-8', 'replace')[-300:]}")
    return np.frombuffer(r.stdout, dtype=np.float32).astype(np.float64), sr


def song_path(song):
    p = Path(song)
    if not p.exists() and not p.is_absolute():
        q = songs_dir() / song
        if q.exists():
            p = q
        elif (songs_dir() / slugify(song)).exists():
            p = songs_dir() / slugify(song)
        elif songs_dir().exists():  # by title
            for sj in songs_dir().glob("*/song.json"):
                try:
                    if json.loads(sj.read_text(encoding="utf-8")).get("title", "").lower() == song.lower():
                        p = sj.parent
                        break
                except Exception:  # noqa: BLE001
                    continue
    if p.is_file():
        p = p.parent
    if not (p / "song.json").exists():
        raise SystemExit(f"not a song folder (no song.json): {p}")
    return p.resolve()


def read_cfg(folder: Path):
    return json.loads((folder / "song.json").read_text(encoding="utf-8-sig"))


def write_cfg(folder: Path, cfg):
    clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
    (folder / "song.json").write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")


def rel(folder: Path, p: Path):
    try:
        return Path(p).resolve().relative_to(folder.resolve()).as_posix()
    except ValueError:
        return str(p)


def probe(path):
    r = engines.run([tools.require("ffprobe"), "-v", "error", "-show_entries",
                     "format=duration,bit_rate:stream=codec_name,sample_rate,channels,bits_per_raw_sample",
                     "-of", "json", path])
    j = json.loads(r.stdout)
    st = next((s for s in j.get("streams", []) if s.get("sample_rate")), {})
    return dict(duration=float(j["format"].get("duration", 0)), bitrate=int(j["format"].get("bit_rate", 0) or 0),
                codec=st.get("codec_name"), sr=int(st.get("sample_rate", 0) or 0), channels=st.get("channels"))


# --- new ---------------------------------------------------------------------------------------
def cmd_new(a):
    src = Path(a.audio)
    if not src.exists():
        raise SystemExit(f"file not found: {src}")
    title = a.title or src.stem
    folder = Path(a.dir) if a.dir else songs_dir() / slugify(title)
    if (folder / "song.json").exists() and not a.force:
        old = read_cfg(folder)
        from .fp import content_id
        same = old.get("title") == title and old.get("plus") and (folder / old["plus"]).exists() and \
            content_id(folder / old["plus"]) == content_id(src)
        if same:
            print(f"song folder already exists (same recording): {folder}")
            want = getattr(a, "chord_spelling", None)
            if want and want != old.get("chord_spelling", "standard"):  # given explicitly: update it
                old["chord_spelling"] = want
                write_cfg(folder, old)
                print(f"chord spelling changed to {want} (run `amt import` again to update the score files)")
            return 0
        raise SystemExit(f"EXISTS: a different song already uses the folder {folder}; give another --title or --dir "
                         "(or --force to replace its recording)")
    (folder / "input").mkdir(parents=True, exist_ok=True)
    dst = folder / "input" / ("original" + src.suffix.lower())
    if not dst.exists() or a.force:
        shutil.copy2(src, dst)
    info = probe(dst)
    inst = a.instrument.lower()
    prog, lo, hi = INSTRUMENTS.get(inst, (21, 55, 98))
    cfg = {"title": title, "artist": a.artist or "", "plus": rel(folder, dst),
           "chord_spelling": getattr(a, "chord_spelling", None) or "standard",
           "instrument": {"name": inst, "gm_program": prog, "lowest": None, "highest": None,
                          "comment": "melody range; set automatically by `amt draft` unless given here"},
           "harmony": {"max_voices": 2, "min_interval": 3, "max_interval": 9},
           "sections": {}}
    write_cfg(folder, cfg)
    # "low bitrate" per codec: AAC/Opus/Vorbis are clean at much lower rates than MP3
    limit = {"mp3": 256000, "aac": 160000, "vorbis": 160000, "opus": 128000}.get(info["codec"])
    lossy = bool(limit and info["bitrate"] and info["bitrate"] < limit)
    print(f"song folder: {folder}")
    print(f"recording: {info['codec']}, {info['sr']} Hz, {info['channels']} ch, {info['duration']:.1f} s"
          + (f", {info['bitrate'] // 1000} kbps" if info["bitrate"] else ""))
    if lossy:
        print("NOTE: this is a compressed file at a low bitrate; a better copy (WAV/FLAC or a high-bitrate MP3) "
              "gives a cleaner separation, if one exists.")
    if info["duration"] > 600:
        print("NOTE: longer than 10 minutes: MVSep's free plan accepts at most 10 minutes (and 100 MB) per file, "
              "so the separation needs a premium MVSep account, or your own stems or minus "
              "(amt separate --part/--backing or --minus); every step also takes proportionally longer.")
    return 0


# --- status ------------------------------------------------------------------------------------
STEPS = [
    ("separate", lambda f, c: (f / "stems" / "part.flac").exists() or bool(c.get("stem"))),
    ("grid", lambda f, c: "grid" in c),
    ("chords", lambda f, c: (f / "chords" / "bars.json").exists()),
    ("draft", lambda f, c: (f / "draft" / "auto" / "score.musicxml").exists()),
    ("kit", lambda f, c: (f / "ai" / "BRIEF.md").exists()),
    ("transcribe (AI agent)", lambda f, c: any((f / "ai").glob("*.ly")) and any(p.name != "skeleton.ly" for p in (f / "ai").glob("*.ly"))),
    ("import", lambda f, c: (f / "score" / "score.musicxml").exists()),
    ("plus", lambda f, c: plus_fresh(f)),
    ("video", lambda f, c: any((f / "video").glob("*_plus.mp4"))),
]


def cmd_status(a):
    folder = song_path(a.song)
    cfg = read_cfg(folder)
    print(f"{cfg.get('title')} — {folder}")
    nxt = None
    for name, done in STEPS:
        ok = done(folder, cfg)
        print(f"  [{'x' if ok else ' '}] {name}")
        if not ok and nxt is None:
            nxt = name
    if "grid" in cfg:
        g = cfg["grid"]
        print("  grid: " + ", ".join(f"{k}={v}" for k, v in g.items()))
    print(f"next: {nxt or 'all done'}")
    return 0


# --- separation --------------------------------------------------------------------------------
def cmd_token(a):
    from . import separate
    tok = None
    if a.ask:
        tok = separate.ask_token()
        if tok is None:
            print("NO_WINDOW: the window could not be shown or was cancelled; nothing saved")
            return 1
    elif a.prompt:  # typed by the user himself in his own terminal; nothing is echoed
        import getpass
        tok = getpass.getpass("MVSep API key (paste it, then Enter; nothing is shown): ").strip() or None
    if tok:
        separate.save_token(tok)
        print("saved the MVSep token (in the data folder on this computer only)")
    tok = separate.get_token()
    if not tok:
        print("NO_TOKEN: no MVSep token saved yet")
        return 1
    ok, msg = separate.check_token(tok)
    print(msg)
    return 0 if ok else 1


STEM_FILES = ("part.flac", "backing.flac", "part.mp3", "backing.mp3")


def _recover_stems(stems):
    """A publish interrupted midway leaves the previous set in stems/_previous: put it back."""
    prev = stems / "_previous"
    if not prev.exists():
        return
    for f in STEM_FILES:
        if (prev / f).exists():
            os.replace(prev / f, stems / f)
    shutil.rmtree(prev, ignore_errors=True)
    print("restored the previous stems (an earlier change was interrupted)")


def _publish_stems(stems, stage, names):
    """Replace the live set of files by the staged set as one unit: the live files are moved to
    stems/_previous first; if any move fails, everything is moved back (the old set stays complete)."""
    _recover_stems(stems)
    prev = stems / "_previous"
    prev.mkdir()
    moved, placed = [], []
    try:
        for f in names:
            if (stems / f).exists():
                os.replace(stems / f, prev / f)
                moved.append(f)
        for f in names:
            os.replace(stage / f, stems / f)
            placed.append(f)
    except OSError as e:
        for f in placed:
            os.replace(stems / f, stage / f)
        for f in moved:
            os.replace(prev / f, stems / f)
        shutil.rmtree(prev, ignore_errors=True)
        raise SystemExit(f"STEMS_IN_USE: could not replace the stems ({type(e).__name__}); the previous stems are "
                         "kept. Close any program using them and try again")
    shutil.rmtree(prev, ignore_errors=True)
    shutil.rmtree(stage, ignore_errors=True)


def cmd_separate(a):
    folder = song_path(a.song)
    cfg = read_cfg(folder)
    stems = folder / "stems"
    stems.mkdir(exist_ok=True)
    _recover_stems(stems)
    if a.part:  # already separated elsewhere: take those files
        for src, name in ((a.part, "part"), (a.backing, "backing")):
            if not src:
                raise SystemExit("give both --part and --backing")
            if not Path(src).exists():
                raise SystemExit(f"file not found: {src}")
        # both decoded to FLAC (44.1 kHz stereo, audio only) in a staging folder first: every later step reads
        # FLAC whatever the given format was (AAC/M4A cannot be read by soundfile), the live pair is only
        # replaced when both decodes worked, and --part/--backing may point at the live files (even swapped)
        stage = stems / "_staging"
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir()
        for src, name in ((a.part, "part"), (a.backing, "backing")):
            engines.run([tools.require("ffmpeg"), "-v", "error", "-y", "-i", src, "-map", "0:a:0", "-map_metadata", "-1",
                         "-ac", "2", "-ar", "44100", "-sample_fmt", "s32", stage / (name + ".flac")])
        for name in ("part", "backing"):  # the listening copies are staged too
            engines.run([tools.require("ffmpeg"), "-v", "error", "-y", "-i", stage / (name + ".flac"), "-b:a", "192k",
                         stage / (name + ".mp3")])
        _publish_stems(stems, stage, STEM_FILES)
        for name in ("part", "backing"):
            cfg["stem" if name == "part" else "backing"] = rel(folder, stems / (name + ".flac"))
        write_cfg(folder, cfg)
        print(f"using the given stems: {cfg['stem']}, {cfg['backing']}")
        return 0
    from . import separate
    src = folder / cfg["plus"]
    if a.minus:
        pf, bf, ok = separate.subtract_minus(src, Path(a.minus), stems)
        cfg["stem"], cfg["backing"] = rel(folder, pf), rel(folder, bf)
        write_cfg(folder, cfg)
        return 0 if ok else 1
    pf, bf = separate.separate(src, stems, instrument=a.instrument or cfg["instrument"]["name"], passes=a.passes)
    cfg["stem"], cfg["backing"] = rel(folder, pf), rel(folder, bf)
    write_cfg(folder, cfg)
    print("listen: stems/part.mp3 (only the part) and stems/backing.mp3 (everything else)")
    return 0


# --- grid --------------------------------------------------------------------------------------
def _envelope(path, sr=11025, hop=256):
    import librosa
    y, _ = load_mono(path, sr)
    if len(y) < 2048:
        raise SystemExit(f"{Path(path).name} has (almost) no audio")
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=hop)[0]
    db = 20 * np.log10(rms + 1e-9)
    t = np.arange(len(db)) * hop / sr
    return t, db


def _active_span(path, rel_db=-35.0, min_len=0.15):
    t, db = _envelope(path)
    on = db > (np.percentile(db, 99) + rel_db)
    k = max(1, int(min_len / (t[1] - t[0])))
    run = np.convolve(on.astype(float), np.ones(k), "same") >= k * 0.8
    idx = np.where(run)[0]
    if not len(idx):
        return 0.0, t[-1]
    return float(t[idx[0]] - min_len / 2), float(t[idx[-1]] + min_len / 2)


def _last_onset(path):
    """time of the last clear attack (the final chord's start, not its decay)."""
    import librosa
    y, sr = load_mono(path, 11025)
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=256)
    pk = librosa.util.peak_pick(env, pre_max=5, post_max=5, pre_avg=10, post_avg=10, delta=0.0, wait=5)
    strong = [i for i in pk if env[i] > 0.25 * np.percentile(env[pk], 95)] if len(pk) else []
    return float(strong[-1] * 256 / sr) if strong else None


def _accent_ratio(backing, downs, beat):
    """6/4 bars from the beat model: low-band (< 300 Hz) spectral flux on beat 4 relative to beat 1.
    A waltz counted in two-bar groups has its bass on beat 4 as strong as on beat 1."""
    import librosa
    y, sr = load_mono(backing, 11025)
    S = np.abs(librosa.stft(y, n_fft=1024, hop_length=128))
    f = librosa.fft_frequencies(sr=sr, n_fft=1024)
    flux = np.maximum(0, np.diff(np.log1p(100 * S[f < 300]), axis=1)).sum(axis=0)

    def at(x):
        i = int(round(x * sr / 128))
        return float(flux[max(0, i - 2):i + 3].max(initial=0))
    one = [at(d) for d in downs]
    four = [at(d + 3 * beat) for d in downs]
    others = [at(d + k * beat) for d in downs for k in (1, 2, 4, 5)]
    if not one or np.mean(one) <= 0 or np.mean(four) < 1.2 * np.mean(others):
        return 0.0
    return float(np.mean(four) / np.mean(one))


def _meter_vote(meters):
    w = {}
    for m in meters or []:
        w[m.get("meter", "4/4")] = w.get(m.get("meter", "4/4"), 0) + (m.get("end", 0) - m.get("start", 0))
    return max(w, key=w.get) if w else "4/4", w


def _key_from(j, chords_bars=None):
    """tsumugi gives a key signature ('C'); decide major/minor from the chords: tonic vs relative minor."""
    keys = j.get("keys") or []
    if not keys:
        return None
    k = max(keys, key=lambda x: x["end"] - x["start"])["key"]
    root = k.split(":")[0]
    if "min" in k.lower() or k.endswith("m"):
        return root.rstrip("m").lower()
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    flats = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}
    r = names.index(flats.get(root, root)) if flats.get(root, root) in names else 0
    rel_minor = names[(r + 9) % 12]
    dur = {"maj": 0.0, "min": 0.0}
    chords = j.get("chords", [])
    for c in chords:
        lab = c.get("chord", "N")
        if lab in ("N", "X"):
            continue
        cr, _, q = lab.split("/")[0].partition(":")  # "C/E" (major, no colon) or "A:m7/G"
        cr = flats.get(cr, cr)
        d = c["end"] - c["start"]
        minor = q.startswith("m") and not q.startswith("maj")
        if cr == names[r] and not minor:
            dur["maj"] += d
        if cr == rel_minor and minor:
            dur["min"] += d
    last = next((c["chord"] for c in reversed(chords) if c.get("chord") not in ("N", "X")), "").split("/")[0]
    lq = last.partition(":")[2]
    lminor = lq.startswith("m") and not lq.startswith("maj")
    if flats.get(last.split(":")[0], last.split(":")[0]) == rel_minor and lminor:
        dur["min"] += 5
    if flats.get(last.split(":")[0], last.split(":")[0]) == names[r] and not lminor:
        dur["maj"] += 5
    if dur["min"] > dur["maj"]:
        return {"A#": "b-", "D#": "e-", "G#": "g#", "C#": "c#", "F#": "f#"}.get(rel_minor, rel_minor.lower())
    return {"A#": "B-", "D#": "E-", "G#": "A-", "C#": "D-", "F#": "F#"}.get(names[r], names[r])


def _backing_beats(folder, cfg):
    cdir = folder / "chords"
    cdir.mkdir(exist_ok=True)
    wav = cdir / "backing44.wav"
    mid = cdir / "backing_tsu.mid"
    js = cdir / "backing_beats.json"
    from .fp import content_id
    fp = content_id(folder / cfg["backing"])
    srcf = cdir / "source.json"
    old = json.loads(srcf.read_text(encoding="utf-8")).get("fp") if srcf.exists() else None
    if old is not None and old != fp:  # a new backing: its beats and chords must be found again
        for f in (wav, mid, js, cdir / "bars.json", cdir / "tempo_map.json"):
            f.unlink(missing_ok=True)
        print("the backing changed since the last run: beats and chords are computed again")
    srcf.write_text(json.dumps({"fp": fp}), encoding="utf-8")
    if not wav.exists():
        engines.to_wav(folder / cfg["backing"], cdir / "backing44.part.wav", sr=44100)
        (cdir / "backing44.part.wav").replace(wav)
    if not mid.exists():
        print("transcribing the backing (tsumugi)…", flush=True)
        engines.tsumugi_notes(wav, cdir / "backing_tsu.part.mid", "default", log=cdir / "tsu.log")
        (cdir / "backing_tsu.part.mid").replace(mid)
    if not js.exists():
        print("beats, meter, chords and key from the backing transcription (tsumugi beat/chord model)…", flush=True)
        engines.tsumugi_beats(mid, cdir / "backing_beats.part.json", log=cdir / "beats.log")
        (cdir / "backing_beats.part.json").replace(js)
    return json.loads(js.read_text(encoding="utf-8"))


TEMPO_MAP_DECODER = "structured"  # tempo-map decoder (direct / structured / adaptive): the best grid in our tests
TEMPO_MAP_MODE = "dense"


def _tempo_map_beats(folder, cfg):
    """Beats, downbeats and meter straight from the backing audio: tempo-map (Beat This small0, CPU).
    Run after _backing_beats (which converts the backing and drops stale results)."""
    cdir = folder / "chords"
    js = cdir / "tempo_map.json"
    if js.exists():  # made with another decoder (an older version of this tool): compute again
        an = json.loads(js.read_text(encoding="utf-8")).get("analysis") or {}
        if an.get("decoder") != TEMPO_MAP_DECODER:
            js.unlink()
    if not js.exists():
        print(f"beats, downbeats and meter from the backing audio (tempo-map, Beat This, {TEMPO_MAP_DECODER} "
              "decoder)…", flush=True)
        engines.tempo_map(cdir / "backing44.wav", cdir / "tempo_map.part.json", decoder=TEMPO_MAP_DECODER,
                          mode=TEMPO_MAP_MODE, log=cdir / "tempo_map.log")
        (cdir / "tempo_map.part.json").replace(js)
    t = json.loads(js.read_text(encoding="utf-8"))
    beats = [b["time"] for b in t.get("beats", [])]
    downs = [b["time"] for b in t.get("beats", []) if b.get("downbeat")]
    # meter: beats per bar, weighted by how long each meter lasts
    mc = t.get("meter_changes") or []
    end = beats[-1] if beats else 0.0
    w = {}
    for i, m in enumerate(mc):
        stop = mc[i + 1]["time"] if i + 1 < len(mc) else end
        w[m["beats_per_bar"]] = w.get(m["beats_per_bar"], 0.0) + max(0.0, stop - m["time"])
    if not w and len(downs) >= 2:  # no meter given: the beat count between downbeats
        bt = np.array(beats)
        counts = [int(((bt >= a - 1e-6) & (bt < b - 1e-6)).sum()) for a, b in zip(downs, downs[1:])]
        for c in counts:
            w[c] = w.get(c, 0.0) + 1
    meter = max(w, key=w.get) if w else None
    return {"beats": beats, "downbeats": downs, "meter": meter, "meter_weights": w}


def fill_gaps(beats):
    """Beats missing inside the list (a break, a stop, a quiet bar) put back, evenly spaced: a gap of about
    n local beat lengths gets n - 1 beats, so the bars keep counting through it."""
    bt = np.asarray(beats, float)
    if len(bt) < 4:
        return bt
    ib = np.diff(bt)
    out = [bt[0]]
    for i, d in enumerate(ib):
        near = np.r_[ib[max(0, i - 8):i], ib[i + 1:i + 9]]
        local = float(np.median(near)) if len(near) else d
        n = int(round(d / local)) if local > 0 else 1
        if n >= 2:
            out += list(bt[i] + d * np.arange(1, n) / n)
        out.append(bt[i + 1])
    return np.array(out)


def _line_fit(beats, lo=None, hi=None):
    """A robust straight line through beat times (each beat's index counted step by step).
    Returns slope (s/beat), intercept, residuals, inlier mask and the beats used."""
    bt = np.asarray(beats, float)
    if lo is not None:
        sel = bt[(bt >= lo) & (bt <= hi)]
        bt = sel if len(sel) >= 8 else bt
    beat0 = float(np.median(np.diff(bt)))
    k = np.r_[0, np.cumsum(np.maximum(1, np.round(np.diff(bt) / beat0)).astype(int))]
    m = np.ones(len(k), bool)
    for _ in range(8):
        slope, icpt = np.polyfit(k[m], bt[m], 1)
        resid = bt - (slope * k + icpt)
        new = np.abs(resid) < max(0.05, 3 * np.std(resid[m]))
        if (new == m).all() or new.sum() < 8:
            break
        m = new
    return float(slope), float(icpt), resid, m, bt


def cross_check(tm_beats, tm_meter, tsu_beats, tsu_meter, lo, hi):
    """Warnings when tempo-map and tsumugi disagree on the tempo (median beat length over the music, more
    than 4 %) or the meter. Either disagreeing means one of them is wrong somewhere: the user must check
    the click track carefully."""
    out = []

    def med(b):
        b = np.asarray(b, float)
        b = b[(b >= lo) & (b <= hi)] if ((b >= lo) & (b <= hi)).sum() >= 8 else b
        return float(np.median(np.diff(b))) if len(b) >= 3 else None
    a, b = med(tm_beats), med(tsu_beats)
    if a and b and abs(a / b - 1) > 0.04:
        out.append(f"WARNING: the two beat detectors disagree on the tempo: tempo-map {60 / a:.1f} bpm, tsumugi "
                   f"{60 / b:.1f} bpm. Ask the user to check the click track very carefully (twice too fast or "
                   "slow? clicks drifting off the beat?).")
    if tm_meter and tsu_meter and int(tm_meter) != int(tsu_meter):
        out.append(f"WARNING: the two beat detectors disagree on the meter: tempo-map {tm_meter}/4, tsumugi "
                   f"{tsu_meter}/4. Ask the user to check the click track very carefully (does the high click fall "
                   "on every bar line, or every other one?).")
    return out


def click_track(folder, cfg, grid, out, which="plus", gain_db=-4.0):
    """The recording with a click on every beat (high click on beat 1), to check the grid by ear."""
    import soundfile as sf
    src = folder / (cfg["plus"] if which == "plus" else cfg["backing"])
    tmp = folder / "grid" / "_click_src.wav"
    engines.to_wav(src, tmp, sr=44100, mono=True)
    y, sr = sf.read(str(tmp))
    tmp.unlink()
    out_y = y * 0.7

    def click(f, n=int(0.04 * 44100)):
        t = np.arange(n) / sr
        return np.sin(2 * np.pi * f * t) * np.exp(-t / 0.008)
    hi, lo = click(1760), click(1175)
    amp = 10 ** (gain_db / 20) * max(0.2, np.percentile(np.abs(y), 99.5))
    nb = grid.bar_start_beat(grid.bars) + grid.meter + 1
    for b in range(0, nb):
        tt = grid.time_of(b)
        if tt < 0:
            continue
        i = int(tt * sr)
        is_down = b >= grid.pickup and (b - grid.pickup) % grid.meter == 0
        c = hi if is_down else lo * 0.6
        if i + len(c) < len(out_y):
            out_y[i:i + len(c)] += amp * c
    out_y /= max(1.0, np.abs(out_y).max() / 0.95)
    from .s2s.audio import write_mp3
    write_mp3(out_y, sr, out)
    return out


def cmd_grid(a):
    folder = song_path(a.song)
    cfg = read_cfg(folder)
    if not cfg.get("backing"):
        raise SystemExit("separate the part first (amt separate)")
    gdir = folder / "grid"
    gdir.mkdir(exist_ok=True)
    report = []
    prev = cfg.get("grid") or {}
    if prev and not getattr(a, "redetect", False):
        # a re-run or correction of a grid the user may already have checked: keep its meter, pickup and bar
        # count unless given again (or --redetect)
        kept = []
        if a.meter is None and prev.get("meter"):
            a.meter = prev["meter"]
            kept.append(f"meter {a.meter}/4")
        if a.pickup is None and "pickup_beats" in prev:
            a.pickup = prev["pickup_beats"]
            kept.append(f"pickup {a.pickup}")
        if kept:
            report.append("kept from the previous grid: " + ", ".join(kept) + " (give --meter / --pickup / --bars "
                          "to change them, or --redetect to detect everything afresh)")
    inherit = prev.get("bars") if prev and not getattr(a, "redetect", False) and a.bars is None else None

    def choose_bars(computed, bpm_eff, meter_eff):
        """--bars, else the previous grid's count if the tempo and meter that came out are the same as
        before (a moved bar 1 keeps the count), else the newly computed count."""
        if a.bars:
            return a.bars
        if inherit:
            pb = prev.get("bpm")
            same = meter_eff == prev.get("meter") and (
                (pb is None and bpm_eff is None)
                or (pb is not None and bpm_eff is not None and abs(float(pb) - float(bpm_eff)) < 0.01))
            if same:
                report.append(f"kept the previous grid's {inherit} bars (same tempo and meter; --bars to change)")
                return inherit
            report.append(f"the tempo or meter differs from the previous grid ({pb or 'moving'} bpm, "
                          f"{prev.get('meter')}/4 -> {bpm_eff or 'moving'} bpm, {meter_eff}/4): "
                          f"bar count recomputed: {computed} (was {inherit})")
        return computed
    if a.bpm and a.bar1 is not None:  # manual grid
        meter_m = a.meter or 4
        # up to the last clear attack (the final chord), like the automatic grid
        last = _last_onset(folder / cfg["plus"]) or probe(folder / cfg["backing"])["duration"]
        computed = max(1, int(math.floor((last - a.bar1) / (60 / a.bpm * meter_m) + 0.1)) + 1)
        grid_cfg = {"bpm": a.bpm, "bar1": a.bar1, "meter": meter_m, "pickup_beats": a.pickup or 0,
                    "bars": choose_bars(computed, a.bpm, meter_m)}
        report.append("grid given by hand")
    else:
        j = _backing_beats(folder, cfg)  # tsumugi: chords and key, and a second opinion on tempo and meter
        tsu_meter_s, tsu_votes = _meter_vote(j.get("meters"))
        tsu_num = tsu_meter_s.partition("/")[0]
        try:
            tm = _tempo_map_beats(folder, cfg)
            why = "found too few beats in the backing"
        except (Exception, SystemExit) as e:  # noqa: BLE001  (e.g. not installed yet: an update without setup)
            tm, why = None, f"did not run ({str(e).strip().splitlines()[0][:160] if str(e).strip() else type(e).__name__})"
        beats = np.array(tm["beats"] if tm else [])
        downs = np.array(tm["downbeats"] if tm else [])
        source = f"tempo-map ({TEMPO_MAP_DECODER})"
        if len(beats) < 8 or len(downs) < 2:  # tempo-map gave nothing usable: tsumugi's beats instead
            report.append(f"WARNING: tempo-map {why}; using tsumugi's beats instead (less accurate; `amt setup` "
                          "installs tempo-map). Check the click track carefully.")
            beats, downs, tm = np.array(j.get("beats", [])), np.array(j.get("downbeats", [])), None
            source = "tsumugi"
        n0 = len(beats)
        beats = fill_gaps(beats)
        if len(beats) > n0:
            report.append(f"{len(beats) - n0} beats missing in gaps (breaks, stops) were filled in, evenly spaced")
        if len(beats) < 8 or len(downs) < 2:
            raise SystemExit("the beat model found too few beats in the backing; give the grid by hand: "
                             "amt grid SONG --bpm X --bar1 SECONDS [--meter 4] [--pickup 0]")
        mus0, mus1 = _active_span(folder / cfg["plus"], -40)
        part0, part1 = _active_span(folder / cfg["stem"], -30) if cfg.get("stem") else (mus0, mus1)
        # tempo: a robust straight line through the beats (each beat's index counted step by step)
        slope, icpt, resid, m, bt = _line_fit(beats, mus0 - 1.0, mus1 + 1.0)
        beat = float(slope)
        bpm = 60 / beat
        if abs(bpm - round(bpm)) < 0.06:
            bpm = float(round(bpm))
        p95 = float(np.percentile(np.abs(resid[m]), 95))
        steady = m.mean() >= 0.9 and p95 < 0.035
        if a.bpm:  # the user's tempo (e.g. half or double): a constant grid at that tempo, phase from the beats
            bpm, beat, steady = float(a.bpm), 60.0 / float(a.bpm), True
        report.append(f"beats ({source}): {len(bt)} ({(~m).sum()} off the line), tempo {60 / slope:.2f} bpm, "
                      f"95% of beats within {1000 * p95:.0f} ms of a steady tempo")
        # meter: tempo-map's beats per bar (tsumugi's vote if tempo-map has none); 6/4 is usually a waltz
        # counted in two-bar groups
        if tm and tm["meter"]:
            meter = int(tm["meter"])
            report.append(f"meter from tempo-map: {meter}/4; tsumugi's vote: {tsu_meter_s} (by duration: "
                          + ", ".join(f"{kk} {v:.0f} s" for kk, v in sorted(tsu_votes.items(), key=lambda x: -x[1]))
                          + ")")
        else:
            num, _, den = tsu_meter_s.partition("/")
            meter = int(num) if num.isdigit() else 4
            report.append(f"meter from tsumugi: {tsu_meter_s} (by duration: "
                          + ", ".join(f"{kk} {v:.0f} s" for kk, v in sorted(tsu_votes.items(), key=lambda x: -x[1]))
                          + ")")
            if den and den != "4":
                report.append(f"WARNING: {tsu_meter_s} is not a quarter-note meter; counted as {meter} beats per bar")
        if tm:
            report += cross_check(beats, meter, j.get("beats", []), int(tsu_num) if tsu_num.isdigit() else None,
                                  mus0 - 1.0, mus1 + 1.0)
        if meter == 6:
            r = _accent_ratio(folder / cfg["backing"], downs, beat)
            if r is not None and r > 0.6:
                meter = 3
                report.append(f"the bass accents beat 4 of the 6/4 bar as strongly as beat 1 ({r:.2f}): a 3/4 waltz")
        if a.meter:
            meter = a.meter
        # bar 1: a downbeat where the music starts (nearest within half a beat, else the next one),
        # moved back by whole bars while the music already plays there
        cand = downs[downs >= mus0 - 0.5 * beat]
        bar1 = float(cand[0]) if len(cand) else float(downs[0])
        while bar1 - meter * beat >= mus0 - 0.5 * beat:
            bar1 -= meter * beat
        if a.bar1 is not None:
            bar1 = a.bar1
        elif steady:  # onto the fitted beat line
            bar1 = icpt + round((bar1 - icpt) / beat) * beat
        bar_len = meter * 60 / bpm
        pickup = 0
        if part0 < bar1 - 0.3 * beat:
            pickup = int(min(meter - 1, math.ceil((bar1 - part0) / beat - 0.25)))
        if a.pickup is not None:
            pickup = a.pickup
            if pickup:
                report.append(f"{pickup}-beat pickup (as given or kept)")
        elif pickup:
            report.append(f"the part starts {bar1 - part0:.2f} s before bar 1: {pickup}-beat pickup (detected)")
        if steady:
            b1 = round(float(bar1), 3)
            last = _last_onset(folder / cfg["plus"]) or mus1
            nbars = choose_bars(int(math.floor((last - b1) / bar_len + 0.1)) + 1, round(bpm, 3), meter)
            grid_cfg = {"bpm": round(bpm, 3), "bar1": b1, "meter": meter, "pickup_beats": pickup, "bars": nbars}
            report.append("tempo is steady: constant-tempo grid")
        else:
            # follow the tempo: the model's beats from the pickup (or bar 1) to the end
            i1 = int(np.argmin(np.abs(beats - bar1)))  # the measured beat that is bar 1
            if abs(beats[i1] - bar1) > 0.25 * beat:
                report.append(f"WARNING: no measured beat near {bar1:.3f} s; bar 1 is put on the nearest one, "
                              f"{beats[i1]:.3f} s")
            pre = beats[max(0, i1 - pickup):i1]
            if len(pre) < pickup:  # the beat model starts too late for the pickup: extend it backwards
                d = float(beats[i1 + 1] - beats[i1]) if i1 + 1 < len(beats) else beat
                first = pre[0] if len(pre) else beats[i1]
                pre = np.r_[[first - d * k for k in range(pickup - len(pre), 0, -1)], pre]
            btf = np.r_[pre, beats[i1:]]
            btf = btf[btf <= mus1 + 2 * beat]
            if len(btf) < meter * 2 + pickup:
                raise SystemExit("too few measured beats after bar 1 for a moving-tempo grid; give the grid by hand")
            if abs(btf[pickup] - beats[i1]) > 1e-6:  # bar 1 must stay on the chosen downbeat
                raise SystemExit("internal error: the moving-tempo grid moved bar 1; give the grid by hand")
            (gdir / "beats.txt").write_text("\n".join(f"{x:.4f}" for x in btf) + "\n", encoding="utf-8")
            nbars = choose_bars(int((len(btf) - pickup) // meter), None, meter)
            grid_cfg = {"beats_file": "grid/beats.txt", "meter": meter, "pickup_beats": pickup, "bars": nbars}
            report.append("WARNING: the tempo moves (rubato / tempo changes): the grid follows the measured beats "
                          "(grid/beats.txt). Check the click track carefully.")
        key = _key_from(j)
        if key and not cfg.get("key"):
            cfg["key"] = key
            report.append(f"key: {key} (music21 name: lower case = minor)")
        if meter != 4:
            report.append(f"NOTE: {meter}/4 time.")
    grid = Grid.from_config({"grid": grid_cfg}, str(folder))  # validate before saving anything
    if grid.bars < 1 or grid.time_of(0) < -60 * grid.meter:
        raise SystemExit(f"the grid does not fit this recording: {grid_cfg}")
    cfg["grid"] = grid_cfg
    report.append(f"grid: {json.dumps(grid_cfg)}; bar 1 at {grid.bar_time(1):.3f} s; "
                  f"last bar {grid.bars} ends {grid.bar_time(grid.bars) + grid.beat_len(grid.bar_start_beat(grid.bars)) * grid.meter:.1f} s")
    out = click_track(folder, cfg, grid, gdir / "click_check.mp3")
    write_cfg(folder, cfg)
    report.append(f"click track (high click = beat 1 of each bar): {rel(folder, out)}")
    (gdir / "report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    return 0


# --- chords ------------------------------------------------------------------------------------
def cmd_chords(a):
    folder = song_path(a.song)
    cfg = read_cfg(folder)
    _backing_beats(folder, cfg)
    import sys as _s
    from .s2s import chords as ch
    argv = _s.argv
    _s.argv = ["chords", str(folder), str(folder / "chords" / "backing_beats.json"), str(folder / "chords" / "bars.json")]
    try:
        ch.main()
    finally:
        _s.argv = argv
    return 0


# --- draft (stem2score) ------------------------------------------------------------------------
def _auto_range(folder, cfg):
    inst = cfg.setdefault("instrument", {})
    if inst.get("lowest") and inst.get("highest"):
        return
    z = np.load(folder / cfg.get("work_dir", "work") / "crepe_f0.npz")
    f0 = z["crepe_f0"][(z["crepe_conf"] > 0.6) & np.isfinite(z["crepe_f0"]) & (z["crepe_f0"] > 0)]
    _, dlo, dhi = INSTRUMENTS.get(inst.get("name", ""), (0, 40, 100))
    if len(f0) < 20:  # no confident pitch (silent, rhythm-only or poorly separated part): the instrument's range
        lo, hi = dlo + 2, dhi - 3
        print("NOTE: the pitch tracker found (almost) no clear pitch in the part; using the instrument's usual range")
    else:
        m = 69 + 12 * np.log2(f0 / 440)
        lo, hi = np.percentile(m, 2), np.percentile(m, 99.9)
    inst["lowest"] = int(max(dlo - 7, math.floor(lo) - 2))  # below: left hand / accompaniment
    inst["highest"] = int(max(dhi, math.ceil(hi) + 3))       # nothing to lose up there: keep it wide
    inst["comment"] = (f"melody range measured from the part ({inst['lowest']}..{inst['highest']}); notes below "
                       "it count as the left hand / accompaniment and are left out")
    write_cfg(folder, cfg)
    print(f"melody range: MIDI {inst['lowest']}..{inst['highest']}")


def cmd_draft(a):
    folder = song_path(a.song)
    cfg = read_cfg(folder)
    if "grid" not in cfg:
        raise SystemExit("make the beat grid first (amt grid)")
    from .s2s import analyze, extract
    print("== analyze (CREPE pitch, tsumugi notes, basic-pitch, CQT); long on a CPU, cached", flush=True)
    analyze.main(str(folder))
    _auto_range(folder, read_cfg(folder))
    print("== extract notes", flush=True)
    no_melody = ("NO_MELODY: none of the note detectors found a melody in the separated part (silent, rhythm-only "
                 "or a poor separation?). Listen to stems/part.mp3; separate again or give better stems "
                 "(amt separate --part/--backing)")
    nj = folder / read_cfg(folder).get("work_dir", "work") / "notes.json"
    nj.unlink(missing_ok=True)  # never judge by an older run's notes
    extract.main(str(folder))  # its own errors are real errors: shown as they are
    notes = json.loads(nj.read_text(encoding="utf-8")).get("notes", [])
    if not any(n.get("kind") == "mel" for n in notes):  # a successful extraction without any melody
        raise SystemExit(no_melody)
    print("== score", flush=True)
    import sys as _s
    from .s2s import score
    argv = _s.argv
    _s.argv = ["score", str(folder), "--version", a.version]
    try:
        score.main()
    finally:
        _s.argv = argv
    od = folder / "draft" / a.version
    if not a.no_audio:
        from .s2s.audio import render
        render(od / "quantized.mid", str(folder / read_cfg(folder)["stem"]), od / "draft_render.mp3")
    print(f"draft score: {rel(folder, od / 'score.musicxml')}")
    return 0


# --- references --------------------------------------------------------------------------------
def cmd_refs(a):
    folder = song_path(a.song)
    rd = folder / "refs"
    rd.mkdir(exist_ok=True)
    for f in a.files:
        src = Path(f)
        dst = rd / src.name
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)
    lines = []
    for f in sorted(rd.iterdir()):
        if f.suffix.lower() in (".mxl", ".musicxml", ".xml"):
            ly = f.with_suffix(".ly")
            if not ly.exists():
                try:
                    engines.musicxml2ly(f, ly)
                except Exception as e:  # noqa: BLE001
                    print(f"  {f.name}: musicxml2ly failed ({str(e).splitlines()[0][:120]})")
            try:
                from .s2s.refdump import dump
                lines.append(dump(str(f)))
            except Exception as e:  # noqa: BLE001
                lines.append(f"### {f.name}: could not read ({e})")
            print(f"  {f.name}" + (" -> " + ly.name if ly.exists() else ""))
        elif f.suffix.lower() == ".pdf":
            print(f"  {f.name} (PDF: read it directly)")
    (rd / "refs_dump.txt").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    print(f"references in {rel(folder, rd)}; text dump: refs/refs_dump.txt")
    return 0


# --- kit for the AI transcriber -----------------------------------------------------------------
def launcher_cmd():
    """The exact command prefix that runs amt on this computer (for briefs and the skill)."""
    from .paths import TOOL
    return f'uv run --no-project --python 3.12 "{(TOOL / "amt.py").as_posix()}"'


def cmd_kit(a):
    folder = song_path(a.song)
    cfg, grid = load_config(folder), None
    from .s2s.grid import load_song
    cfg, grid = load_song(folder)
    ai = folder / "ai"
    inp = ai / "inputs"
    inp.mkdir(parents=True, exist_ok=True)
    (ai / "work").mkdir(exist_ok=True)
    work = Path(cfg["work_dir"])
    shutil.copy2(work / "notes.json", inp / "recording_notes.json")
    draft = folder / "draft" / "auto"
    for src, dst in ((draft / "raw.mid", "recording_notes_raw.mid"), (draft / "score.musicxml", "automatic_score.musicxml")):
        if src.exists():
            shutil.copy2(src, inp / dst)
    if (inp / "automatic_score.musicxml").exists() and not (inp / "automatic_score.ly").exists():
        try:
            engines.musicxml2ly(inp / "automatic_score.musicxml", inp / "automatic_score.ly")
        except Exception:  # noqa: BLE001
            pass
    chords = folder / "chords" / "bars.json"
    if chords.exists():
        shutil.copy2(chords, inp / "chords_per_bar.json")
    if (folder / "chords" / "backing_tsu.mid").exists():
        shutil.copy2(folder / "chords" / "backing_tsu.mid", inp / "backing_transcribed.mid")
    import sys as _s
    from .s2s import aipack
    argv = _s.argv
    _s.argv = ["aipack", str(folder), str(inp / "recording_notes_per_bar.md"), "--version", "auto"] + \
        (["--chords", str(chords)] if chords.exists() else ["--chords", str(_empty_json(inp))])
    try:
        aipack.main()
    finally:
        _s.argv = argv
    from .kit import commands as kc
    kc.passthrough(["skeleton", str(folder), str(ai / "skeleton.ly"),
                    "--instrument", LY_MIDI.get(cfg["instrument"].get("gm_program", 21), "accordion")])
    refs = sorted(p for p in (folder / "refs").glob("*") if p.suffix.lower() in (".mxl", ".musicxml", ".xml", ".pdf", ".ly")) \
        if (folder / "refs").exists() else []
    brief = render_brief(folder, cfg, grid, refs, a.trusted)
    (ai / "BRIEF.md").write_text(brief, encoding="utf-8")
    print(f"wrote {rel(folder, ai / 'BRIEF.md')} and the inputs in {rel(folder, inp)}")
    print(f"deliverable the agent writes: {rel(folder, ai / 'transcription.ly')}")
    print(f"give the transcriber this AMT command prefix with its task: {launcher_cmd()}")
    return 0


def _empty_json(d):
    p = d / "_no_chords.json"
    p.write_text("{}", encoding="utf-8")
    return p


def render_brief(folder, cfg, grid, refs, trusted=None):
    from .paths import PLUGIN
    tpl = (PLUGIN / "skills" / "music-transcriber" / "references" / "transcriber_brief.md").read_text(encoding="utf-8")
    inst = cfg["instrument"].get("name", "accordion")
    # no title and no absolute paths in the brief: SONG / AMT placeholders (the agent gets both with its task)
    key = cfg.get("key", "c")
    names = {"c": "C", "d": "D", "e": "E", "f": "F", "g": "G", "a": "A", "b": "B"}
    kname = (names[key[0].lower()] + key[1:].replace("-", "♭").replace("#", "♯")) + (" minor" if key[:1].islower() else " major")
    g = cfg["grid"]
    if "bpm" in g:
        tempo = f"constant {g['bpm']} bpm"
    else:
        tempo = f"the tempo moves; the measured beats are in `SONG/{rel(folder, folder / g['beats_file'])}` (one time per line)"
    pickup = (f"a {grid.pickup}-beat pickup (measure 0) at {grid.time_of(0):.3f} s, then bar 1 at {grid.bar_time(1):.3f} s"
              if grid.pickup else f"no pickup; bar 1 at {grid.bar_time(1):.3f} s")
    secs = cfg.get("sections") or {}
    form = "\n".join(f"  - bar {k}: {v}" for k, v in sorted(secs.items(), key=lambda x: int(x[0]))) or \
        "  - not known yet: find the form yourself (intro, choruses/verses, solos, outro) and write it into `sections.json`"
    refl = "\n".join(f"  - `SONG/refs/{p.name}`" for p in refs) or "  - none given (work from the recording alone)"
    meter_w = {2: "R2", 3: "R2.", 4: "R1"}.get(grid.meter, f"R4*{grid.meter}")
    from .kit.core import ly_key

    def in_song(p):  # paths inside the song folder are written as SONG/...: no absolute paths in the brief
        r = rel(folder, folder / p)
        return r if Path(r).is_absolute() else "SONG/" + r
    rep = {
        "{{INSTRUMENT}}": inst, "{{STEM}}": in_song(cfg["stem"]),
        "{{BACKING}}": in_song(cfg["backing"]),
        "{{KEY}}": kname, "{{LYKEY}}": ly_key(key), "{{METER}}": f"{grid.meter}/4", "{{TEMPO}}": tempo, "{{PICKUP}}": pickup,
        "{{BARS}}": str(grid.bars), "{{FORM}}": form, "{{REFS}}": refl,
        "{{TRUSTED}}": f"The user trusts `{trusted}` most." if trusted else "Choose the references you find most useful.",
        "{{SLUG}}": "transcription", "{{WHOLE}}": meter_w,
        "{{PARTIAL}}": f"`\\partial 4*{grid.pickup}` for the pickup measure, then " if grid.pickup else "",
        "{{GM}}": str(cfg["instrument"].get("gm_program", 21)),
    }
    for k, v in rep.items():
        tpl = tpl.replace(k, v)
    return tpl


# --- import the transcriber's LilyPond ----------------------------------------------------------
def cmd_import(a):
    folder = song_path(a.song)
    _recover_score(folder)
    from .s2s.grid import load_config, load_song
    load_song(folder)  # (a grid is needed)
    ly = Path(a.ly) if a.ly else _latest_ly(folder)
    # Everything is built in score.staging/ and published as one revision (score/revision.json) at the end,
    # together with the grid it was made for: an interrupted import leaves the previous score folder, the
    # live grid and the plus track as they were.
    stage = folder / "score.staging"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    try:  # it must compile before anything else changes
        engines.lilypond(ly, stage, formats=("pdf",))
    except RuntimeError as e:
        raise SystemExit(f"LilyPond could not compile {ly.name}:\n{str(e)[-1500:]}")
    new_grid, new_beats, note = _pickup_grid(folder, ly)
    # a staged copy of song.json (absolute paths, the new grid) that every import stage reads
    scfg = load_config(folder)
    scfg = {k: v for k, v in scfg.items() if not k.startswith("_")}
    scfg["grid"] = dict(new_grid)
    if new_beats is not None:
        (stage / "_beats.txt").write_text(_beats_text(new_beats), encoding="utf-8")
        scfg["grid"]["beats_file"] = str(stage / "_beats.txt")
    elif "beats_file" in new_grid:
        scfg["grid"]["beats_file"] = str(folder / new_grid["beats_file"])
    staged_song = stage / "_song.json"
    staged_song.write_text(json.dumps(scfg, ensure_ascii=False), encoding="utf-8")
    cfg, grid = load_song(staged_song)
    import sys as _s
    from .s2s import lyimport
    argv = _s.argv
    _s.argv = ["lyimport", str(staged_song), str(ly), str(stage)]
    try:
        lyimport.main()
    finally:
        _s.argv = argv
    chords = folder / "chords" / "bars.json"
    ch = json.loads(chords.read_text(encoding="utf-8")) if chords.exists() else None
    from .s2s.notation import txt_to_musicxml
    txt_to_musicxml(stage / "score.txt", stage / "score.musicxml", cfg, grid, chords=ch)
    from .s2s import feel
    _s.argv = ["feel", str(staged_song), str(stage / "score.musicxml"), str(stage / "score_with_feel.musicxml")]
    try:
        feel.main()
    finally:
        _s.argv = argv
    # (LilyPond's own PDF of the transcriber's file was written by the compile check above)
    ms_error = _musescore_files(folder, stage, cfg)
    from .fp import content_id
    beats_now = new_beats if new_beats is not None else _grid_beats(folder, new_grid)
    rev = {"id": content_id(stage / "score_with_feel.musicxml").split(":")[1][:16] + f"-{int(time.time())}",
           "ly": ly.name, "musescore_files": ms_error is None, "grid": grid_identity(new_grid, beats_now)}
    staged_song.unlink()
    (stage / "_beats.txt").unlink(missing_ok=True)
    (stage / "revision.json").write_text(json.dumps(rev), encoding="utf-8")
    _publish_score(folder, stage)
    # the live grid follows only now that the score built for it is in place
    if new_beats is not None:
        (folder / new_grid["beats_file"]).write_text(_beats_text(new_beats), encoding="utf-8")
    live = read_cfg(folder)
    if live.get("grid") != new_grid:
        live["grid"] = new_grid
        write_cfg(folder, live)
    if note:
        print(note)
    if ms_error:
        raise SystemExit(ms_error)
    print(f"score: score/ (revision {rev['id']}; score.mscz = for MuseScore; score_with_feel.mscz plays with "
          "the recording's timing)")
    return 0


def _beats_text(bt):
    return "\n".join(f"{x:.4f}" for x in bt) + "\n"


def _grid_beats(folder, g):
    if "beats_file" not in g or not (folder / g["beats_file"]).exists():
        return None
    return [float(x) for x in (folder / g["beats_file"]).read_text(encoding="utf-8").split()]


def grid_identity(g, beats=None):
    """What a score was built for: the grid's numbers and (moving tempo) a hash of its measured beats."""
    import hashlib
    ident = {k: g.get(k) for k in ("bpm", "bar1", "meter", "pickup_beats", "bars")}
    if beats is not None:
        ident["beats"] = hashlib.sha1(_beats_text([round(float(x), 4) for x in beats]).encode()).hexdigest()
    return ident


def live_grid_identity(folder):
    g = read_cfg(folder).get("grid", {})
    return grid_identity(g, _grid_beats(folder, g))


def revision_grid(folder):
    try:
        return json.loads((folder / "score" / "revision.json").read_text(encoding="utf-8")).get("grid")
    except (OSError, ValueError):
        return None


def require_score_matches_grid(folder):
    """The score must have been imported for the grid the song has now."""
    rg = revision_grid(folder)
    if rg is not None and rg != live_grid_identity(folder):
        raise SystemExit("GRID_CHANGED: the beat grid changed after the score was imported: run `amt import SONG` "
                         "again first (then `amt plus SONG` and `amt video SONG`)")


def _recover_score(folder):
    """An import interrupted between its two renames leaves score.old/ without score/: put it back."""
    live, old = folder / "score", folder / "score.old"
    if old.exists() and not live.exists():
        os.replace(old, live)
        print("restored the previous score folder (an earlier import was interrupted)")


def _publish_score(folder, stage):
    """score.staging/ -> score/. The old score/ is moved to score.old/ and deleted only once the new
    score/ is in place; on failure it is moved back."""
    import time as _t
    live, old = folder / "score", folder / "score.old"
    _recover_score(folder)
    if old.exists():  # a leftover from a finished publish (score/ exists, see above): safe to drop
        shutil.rmtree(old)
    err = None
    for _ in range(10):
        try:
            if live.exists():
                os.replace(live, old)
            os.replace(stage, live)
            err = None
            break
        except OSError as e:  # Windows: a file in score/ is open in another program
            err = e
            if old.exists() and not live.exists():
                os.replace(old, live)
            _t.sleep(1.0)
    if err is not None:
        raise SystemExit("SCORE_IN_USE: a file in the score folder is open in another program (MuseScore, a PDF "
                         "viewer?): close it and run `amt import` again")
    shutil.rmtree(old, ignore_errors=True)


def score_revision(folder):
    try:
        return json.loads((folder / "score" / "revision.json").read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError):
        return None


def _pickup_grid(folder, ly):
    """If the transcriber wrote a different pickup (\\partial) than the grid has, the grid follows the score:
    -> (grid config, new beat list or None, message or None). Nothing is written here."""
    txt = Path(ly).read_text(encoding="utf-8", errors="replace")
    txt = re.sub(r"%.*", "", txt)
    m = re.search(r"\\partial\s+(\d+)(\.?)(?:\s*\*\s*(\d+)(?:/(\d+))?)?", txt)
    beats = 0.0
    if m:
        beats = 4.0 / int(m.group(1)) * (1.5 if m.group(2) else 1) * int(m.group(3) or 1) / int(m.group(4) or 1)
    if abs(beats - round(beats)) > 1e-6:
        raise SystemExit(f"PICKUP: the score's pickup (\\partial) is {beats:g} beats; only whole beats are supported. "
                         "Write the pickup as whole beats (rests first), e.g. \\partial 4 with an 8th rest and an 8th note.")
    want = int(round(beats))
    g = dict(read_cfg(folder)["grid"])
    have = g.get("pickup_beats", 0)
    if want == have:
        return g, None, None
    bt = None
    if "beats_file" in g:
        bt = _grid_beats(folder, g)
        d = bt[1] - bt[0]
        if want > have:
            bt = [bt[0] - d * k for k in range(want - have, 0, -1)] + bt
        else:
            bt = bt[have - want:]
    g["pickup_beats"] = want
    return g, bt, f"the score has a {want}-beat pickup (the grid had {have}): grid updated"


def _latest_ly(folder):
    lys = [p for p in (folder / "ai").glob("*.ly") if p.name != "skeleton.ly"]
    if not lys:
        raise SystemExit("no LilyPond score in ai/ yet")
    return max(lys, key=lambda p: p.stat().st_mtime)


def _musescore_files(folder, sd, cfg):
    """The MuseScore files in SD; returns None, or the error message (the revision is then published
    without them, so nothing older is left behind)."""
    from .playalong import styles
    spelling = cfg.get("chord_spelling", "standard")
    style = sd / "print.mss"
    style.write_text(styles.print_style(spelling), encoding="utf-8")
    try:
        for name in ("score", "score_with_feel"):
            engines.mscore(["-S", style, "-o", sd / f"{name}.mscz", sd / f"{name}.musicxml"], timeout=600)
        engines.mscore(["-S", style, "-o", sd / "score_musescore.pdf", sd / "score.mscz"], timeout=600)
    except RuntimeError as e:
        for f in ("score.mscz", "score_with_feel.mscz", "score_musescore.pdf"):
            (sd / f).unlink(missing_ok=True)
        if "MUSESCORE_OPEN" in str(e):
            return ("MUSESCORE_OPEN: the score was imported, but the MuseScore files need MuseScore closed: "
                    "close it and run `amt import` again")
        return f"MuseScore export failed (the score was imported without the MuseScore files): {str(e)[:300]}"
    return None


def cmd_open(a):
    folder = song_path(a.song)
    f = folder / "score" / (a.which + ".mscz")
    if not f.exists():
        f = f.with_suffix(".musicxml")
    import subprocess
    exe = tools.require("mscore")
    subprocess.Popen([str(exe), str(f)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"opened {f}")
    return 0


# --- plus: MuseScore's playback of the feel score over the backing -------------------------------
def _no_chord_playback(src, vd):
    """A copy of the score without chord symbols, for the plus render: MuseScore 4 plays chord symbols back
    as piano chords, and the harmonyPlay style setting doesn't stop it from the command line. The chord
    symbols stay in score/, the PDFs and the videos."""
    import zipfile
    src = Path(src)
    work = vd / "work"
    work.mkdir(parents=True, exist_ok=True)
    out = work / ("plus_source" + src.suffix.lower())
    if src.suffix.lower() == ".mscz":
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.endswith(".mscx"):
                    t = data.decode("utf-8")
                    data = re.sub(r"[ \t]*<Harmony\b.*?</Harmony>[ \t]*\r?\n?", "", t, flags=re.S).encode("utf-8")
                zout.writestr(item, data)
    elif src.suffix.lower() in (".musicxml", ".xml"):
        t = src.read_text(encoding="utf-8")
        out.write_text(re.sub(r"[ \t]*<harmony\b.*?</harmony>[ \t]*\r?\n?", "", t, flags=re.S), encoding="utf-8")
    else:
        return src
    return out


def cmd_plus(a):
    folder = song_path(a.song)
    src = plus_source(folder)
    if src is None:
        raise SystemExit("import the score first (amt import)")
    if score_revision(folder) is None:
        raise SystemExit("the score folder was made by an older version: run `amt import SONG` again first")
    require_score_matches_grid(folder)
    vd = folder / "video"
    vd.mkdir(exist_ok=True)
    plus, stamp = vd / "plus.mp3", vd / "plus.json"
    key = plus_key(folder)
    stamp.unlink(missing_ok=True)  # until this run succeeds, any old plus.mp3 counts as stale
    wav = vd / "musescore_playback.wav"
    ogg = vd / "musescore_playback.ogg"
    print("MuseScore renders the score's playback…", flush=True)
    # OGG: MuseScore 4.7 on Windows fails to write WAV/FLAC from the command line; MP3 would add encoder delay
    engines.mscore(["-o", ogg, _no_chord_playback(src, vd)], timeout=1800)
    engines.run([tools.require("ffmpeg"), "-v", "error", "-y", "-i", ogg, "-ar", "44100", wav])
    import sys as _s
    from .s2s import mixplus
    argv = _s.argv
    tmp = vd / "plus.part.mp3"
    _s.argv = ["mixplus", str(folder), str(wav), str(tmp), "--gain", str(a.gain)]
    try:
        mixplus.main()
    finally:
        _s.argv = argv
    tmp.replace(plus)  # published only after the mix and its encoding succeeded
    if plus_key(folder) != key:  # the score or a mix input changed while this ran: do not vouch for it
        raise SystemExit("the score, stems or grid changed while the plus track was made: run `amt plus` again")
    stamp.write_text(json.dumps(dict(key, gain=a.gain)), encoding="utf-8")
    print(f"plus track: {rel(folder, plus)}")
    return 0


def plus_source(folder):
    """The file MuseScore plays for the plus track: the revision's feel .mscz (if it was exported), else
    its feel MusicXML; None before the first import."""
    sd = folder / "score"
    if not (sd / "revision.json").exists() and not (sd / "score_with_feel.musicxml").exists():
        return None
    for f in (sd / "score_with_feel.mscz", sd / "score_with_feel.musicxml"):
        if f.exists():
            return f
    return None


PLUS_KEYS = ("revision", "source", "source_id", "stem", "backing", "grid")


def plus_key(folder):
    """What video/plus.mp3 is made from: the score revision, the exact file MuseScore plays, the stem (sets
    the level), the backing and the grid. The gain is recorded beside it."""
    from .fp import content_id
    cfg = read_cfg(folder)
    src = plus_source(folder)
    g = dict(cfg.get("grid", {}))
    if "beats_file" in g and (folder / g["beats_file"]).exists():
        g["beats"] = content_id(folder / g["beats_file"])

    def cid(k):
        return content_id(folder / cfg[k]) if cfg.get(k) and (folder / cfg[k]).exists() else None
    return {"revision": score_revision(folder), "source": src.name if src else None,
            "source_id": content_id(src) if src else None, "stem": cid("stem"), "backing": cid("backing"),
            "grid": g}


def plus_fresh(folder):
    """True if video/plus.mp3 exists and was made from the current score revision and mix inputs."""
    plus, stamp = folder / "video" / "plus.mp3", folder / "video" / "plus.json"
    if not plus.exists() or not stamp.exists() or score_revision(folder) is None:
        return False
    try:
        old = json.loads(stamp.read_text(encoding="utf-8"))
    except ValueError:
        return False
    return {k: old.get(k) for k in PLUS_KEYS} == plus_key(folder)


# --- video -------------------------------------------------------------------------------------
def cmd_video(a):
    folder = song_path(a.song)
    from .s2s.grid import load_song
    cfg, grid = load_song(folder)
    if not 2 <= grid.meter <= 6:
        raise SystemExit(f"METER: the video generator supports 2/4 to 6/4; this song is {grid.meter}/4")
    vd = folder / "video"
    vd.mkdir(exist_ok=True)
    spec = json.dumps(section_spec(folder, cfg, grid.bars), ensure_ascii=False)
    plus = vd / "plus.mp3"
    require_score_matches_grid(folder)
    use_plus = plus_fresh(folder)
    if plus.exists() and not use_plus and a.only != "minus":
        raise SystemExit("PLUS_STALE: the plus track was made from an older score, backing or grid (or its run was "
                         "interrupted): run `amt plus SONG` first, or `amt video SONG --only minus`")
    import sys as _s
    from .s2s import playalong_song
    argv = _s.argv
    names = {"c": "C", "d": "D", "e": "E", "f": "F", "g": "G", "a": "A", "b": "B"}
    key = cfg.get("key", "")
    kname = (names.get(key[:1].lower(), "") + key[1:].replace("-", "b")) + (" minor" if key[:1].islower() else " major") if key else ""
    _s.argv = ["playalong_song", str(folder), str(folder / "score" / "score.txt"),
               str(folder / "chords" / "bars.json"), str(vd / "song"), "--sections", spec, "--artist", cfg.get("artist", ""),
               "--key", kname] + (["--plus", str(plus)] if use_plus else [])
    try:
        playalong_song.main()
    finally:
        _s.argv = argv
    sj2 = vd / "song" / "song.json"
    sg = json.loads(sj2.read_text(encoding="utf-8"))
    sg["slug"] = slugify(cfg.get("title", "song")).replace("-", "_")
    sg["title"] = cfg.get("title", "")
    sj2.write_text(json.dumps(sg, ensure_ascii=False, indent=1), encoding="utf-8")
    from .playalong import build
    bars = tuple(int(x) for x in a.draft.split("-")) if a.draft else None
    build.run(str(vd / "song"), bars=bars, only=a.only, still=None, work=str(vd / "work"), out=str(vd))
    return 0


def section_spec(folder, cfg, nbars):
    """[[name, first bar, last bar], ...] covering bars 1..nbars. The transcriber's ai/sections.json wins
    over song.json's (the brief lets it correct the form); a pickup entry ("0") names bar 1; entries
    outside the song are dropped."""
    sj = folder / "ai" / "sections.json"
    secs = {}
    if sj.exists():
        try:
            secs = json.loads(sj.read_text(encoding="utf-8-sig"))  # PowerShell writes a BOM
        except ValueError:
            print("NOTE: ai/sections.json is not valid JSON: ignored")
    if not isinstance(secs, dict) or not secs:
        secs = cfg.get("sections") or {}
    named = {}
    for k, v in secs.items():
        try:
            b = int(k)
        except (TypeError, ValueError):
            continue
        b = 1 if b == 0 else b
        if 1 <= b <= nbars and (b not in named or str(k) != "0"):
            named[b] = str(v).strip() or "Section"
    named.setdefault(1, "Intro" if len(named) else "Song")
    starts = sorted(named)
    return [[named[b], b, (starts[i + 1] - 1) if i + 1 < len(starts) else nbars] for i, b in enumerate(starts)]


def cmd_video_bar(a):
    """A time in a video -> the bar (video bar number and score bar number), from that video's own timing
    (VIDEO.timing.json, written beside each finished render, on the video's clock)."""
    folder = song_path(a.song)
    vd = folder / "video"
    if a.video:
        v = Path(a.video)
        v = v if v.exists() else vd / v.name
        side = v.with_suffix(".timing.json")
        if not side.exists():
            raise SystemExit(f"no timing for {v.name} (render it again with `amt video`)")
    else:  # the newest finished video
        sides = sorted(vd.glob("*.timing.json"), key=lambda p: p.stat().st_mtime) if vd.exists() else []
        if not sides:
            raise SystemExit("no finished video yet: run `amt video` first")
        side = sides[-1]
        v = side.with_name(side.name[:-len(".timing.json")] + ".mp4")
    timing = json.loads(side.read_text(encoding="utf-8"))
    off = timing.get("bar_offset", 0)
    t = 0.0
    for x in str(a.time).replace(",", ".").split(":"):  # 83.5, 1:23.5 or 0:01:23
        t = t * 60 + float(x)
    ts = t
    bars = timing["bars"]
    print(f"video: {v.name}")
    if ts < bars[0]["t0"]:
        print(f"{t:.2f} s in the video is before bar 1 (the count-in)")
        return 0
    bar = next((b for b in bars if b["t0"] <= ts < b["t1"]), bars[-1])
    beat = 1 + sum(1 for x in bar["beats"][1:] if x <= ts)
    sb = bar["n"] - off
    print(f"{t:.2f} s in the video = video bar {bar['n']}, beat {beat} = score bar {sb}"
          + (" (the pickup)" if sb == 0 else ""))
    return 0


# --- optional: the bar-by-bar review page --------------------------------------------------------
def cmd_review(a):
    """Bar-by-bar page: notation, play original / score per bar, ok/bad + comment (saved to review.json)."""
    folder = song_path(a.song)
    import sys as _s
    from .s2s import fromtext, review
    vd = folder / "draft" / "final"
    argv = _s.argv
    try:
        _s.argv = ["fromtext", str(folder), str(folder / "score" / "score.txt"), str(vd)]
        fromtext.main()
        _s.argv = ["review", str(folder), "--version", "final"]
        review.main()
    finally:
        _s.argv = argv
    rd = vd / "review"
    print(f"review page: {rel(folder, rd / 'index.html')}")
    if a.port:
        import subprocess
        import sys
        import webbrowser
        url = f"http://127.0.0.1:{a.port}/index.html"
        print(f"serving {url} (marks are saved to {rel(folder, rd / 'review.json')}); stop with Ctrl+C")
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
        subprocess.run([sys.executable, "-m", "amt.s2s.serve", str(rd), str(a.port)])
    return 0
