"""Separate the player's part from the recording with MVSep's server model, run twice.

Pass 1: the model on the original -> part1.  Pass 2: the same model on (original - part1) * 0.9 (the
gain keeps the upload from clipping) -> the remainder it still finds; part = part1 + remainder / 0.9.
Backing = original - part. This two-pass result was judged "perfection" for accordion (the backing has
no accordion left, the part nothing else). Local models were all clearly worse.

The user's own MVSep API token is stored in the data folder (never in a song folder or the plugin):
    amt mvsep-token --ask    the user pastes it into a small window   (--prompt: hidden terminal input)
    amt mvsep-token          check the saved one
It is never given on the command line (that would put it into transcripts and process lists).
Every job is remembered in the song folder (stems/mvsep/passN/job.json), so an interrupted run resumes.
"""
import json
import os
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import engines
from .paths import SECRETS

API = "https://mvsep.com/api"
# instrument -> (MVSep sep_type, stem label of the part); checked against mvsep.com/api/app/algorithms
MODELS = {
    "accordion": (99, "accordion"), "bayan": (99, "accordion"), "garmon": (99, "accordion"),
    "piano": (29, "piano"), "keys": (106, "keys"), "organ": (58, "organ"),
    "guitar": (31, "guitar"), "acoustic-guitar": (66, "acoustic-guitar"), "electric-guitar": (81, "electric-guitar"),
    "violin": (65, "violin"), "strings": (52, "strings"), "saxophone": (61, "saxophone"), "flute": (67, "flute"),
    "trumpet": (71, "trumpet"), "clarinet": (78, "clarinet"), "harmonica": (87, "harmonica"),
    "brass": (107, "brass"), "woodwind": (108, "woodwind"), "voice": (40, "vocals"), "vocals": (40, "vocals"),
}
TOKEN_FILE = SECRETS / "mvsep_token.txt"
PASS2_GAIN = 0.9
SOURCE_CONV = 2  # version of the upload conversion (2: audio stream only, no embedded pictures)
FREE_MAX_SECONDS, FREE_MAX_MB = 600, 100  # MVSep's free plan limits per file (mvsep.com/en/plans)
POLL_MAX_HOURS = 6
DOWNLOAD_HOSTS = ("mvsep.com",)


def _requests():
    import requests
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001
        pass
    return requests


def get_token():
    if os.environ.get("MVSEP_API_TOKEN"):
        return os.environ["MVSEP_API_TOKEN"].strip()
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    return None


def save_token(tok):
    tok = (tok or "").strip()
    if not tok or len(tok) < 10 or any(c.isspace() for c in tok):
        raise SystemExit("that does not look like an MVSep API token (a long string without spaces)")
    SECRETS.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(tok + "\n", encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass


def ask_token():
    """A small window where the user pastes the token himself (it never passes through the chat)."""
    try:
        import tkinter as tk
    except Exception:  # noqa: BLE001
        return None
    result = {}
    try:
        root = tk.Tk()
    except Exception:  # noqa: BLE001  (no display)
        return None
    root.title("MVSep")
    root.attributes("-topmost", True)
    tk.Label(root, text="Вставьте ваш API-ключ MVSep (Ctrl+V или кнопка «Вставить») и нажмите «Сохранить».\n"
                        "Его можно найти на странице mvsep.com/ru/full_api, войдя в свой аккаунт.",
             justify="left", padx=14, pady=10, font=("Segoe UI", 11)).pack()
    e = tk.Entry(root, width=48, show="•", font=("Segoe UI", 12))
    e.pack(padx=14, pady=4)
    e.focus_force()

    def paste(*_):
        try:
            text = root.clipboard_get()
        except Exception:  # noqa: BLE001  (empty clipboard)
            return "break"
        e.delete(0, "end")
        e.insert(0, text.strip())
        return "break"

    def ctrl_key(ev):
        # Ctrl+V by the physical key: Tk binds <<Paste>> to the keysym "v", which a Russian (or any
        # non-Latin) keyboard layout does not produce. keycode 86 = V on Windows, 55 on X11.
        if ev.keycode in (86, 55) and (ev.keysym or "").lower() != "v":
            return paste()
        return None
    e.bind("<Control-KeyPress>", ctrl_key)
    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="Вставить", command=paste)
    e.bind("<Button-3>", lambda ev: menu.tk_popup(ev.x_root, ev.y_root))

    def ok(*_):
        result["t"] = e.get()
        root.destroy()
    row = tk.Frame(root)
    row.pack(pady=10)
    tk.Button(row, text="Вставить", command=paste, width=12).pack(side="left", padx=6)
    tk.Button(row, text="Сохранить", command=ok, width=12).pack(side="left", padx=6)
    tk.Button(row, text="Отмена", command=root.destroy, width=12).pack(side="left", padx=6)
    root.bind("<Return>", ok)
    root.mainloop()
    return (result.get("t") or "").strip() or None


def _http_error(e):
    """A safe one-line description of a requests error (never the URL: it may carry the token)."""
    resp = getattr(e, "response", None)
    if resp is not None:
        return f"HTTP {resp.status_code}"
    return type(e).__name__


def check_token(tok):
    """-> (ok, message). Uses the account endpoint; never prints the token or the raw reply."""
    rq = _requests()
    try:
        r = rq.get(f"{API}/app/user", params={"api_token": tok}, timeout=30)
        j = r.json()
    except Exception as e:  # noqa: BLE001
        return False, f"could not reach mvsep.com ({_http_error(e)})"
    if not isinstance(j, dict) or not j.get("success", True) or "data" not in j:
        return False, f"MVSep did not accept the token (HTTP {r.status_code})"
    d = j["data"] if isinstance(j["data"], dict) else {}
    info = {k: d.get(k) for k in ("premium_enabled", "credits") if k in d}
    return True, "token OK" + (f" ({', '.join(f'{k}: {v}' for k, v in info.items())})" if info else "")


def _premium(tok, minutes=0.0):
    """Can this account process MINUTES of audio above the free limits? True / False from the account
    endpoint (premium spending switched on AND enough premium minutes left); None if it cannot be told."""
    try:
        j = _requests().get(f"{API}/app/user", params={"api_token": tok}, timeout=30).json()
    except Exception:  # noqa: BLE001
        return None
    d = j.get("data") if isinstance(j, dict) else None
    if not isinstance(d, dict) or "premium_enabled" not in d:
        return None
    if not d.get("premium_enabled") or str(d.get("premium_enabled")) == "0":
        return False
    try:
        left = float(d["premium_minutes"])
    except (KeyError, TypeError, ValueError):
        return None  # spending is on, the balance is not reported: let MVSep decide
    return left >= minutes


def credits_needed(secs, multiplier=1):
    """MVSep's charge for one job (mvsep.com/en/credits): standard models (multiplier 1, every model used
    here) count only full minutes, times the model multiplier, minimum 1 credit per job."""
    return max(1, int(secs // 60) * multiplier)


def _check_free_limits(tok, audio: Path):
    """Before an upload: a free account takes at most FREE_MAX_SECONDS and FREE_MAX_MB per file."""
    mb = audio.stat().st_size / (1 << 20)
    try:
        secs = sf.info(str(audio)).duration
    except Exception:  # noqa: BLE001
        secs = 0.0
    if secs <= FREE_MAX_SECONDS and mb <= FREE_MAX_MB:
        return
    if _premium(tok, credits_needed(secs)) is not False:  # premium with credits left, or unknown: MVSep decides
        return
    raise SystemExit(f"MVSEP_LIMIT: this upload is {secs / 60:.1f} min and {mb:.0f} MB; MVSep's free plan accepts at "
                     f"most {FREE_MAX_SECONDS // 60} min and {FREE_MAX_MB} MB per file, and this account has no "
                     "premium minutes switched on for it. Options: premium minutes on mvsep.com (with premium "
                     "spending enabled); stems separated elsewhere (amt separate SONG --part P --backing B); the minus "
                     "(amt separate SONG --minus FILE); or a shorter recording")


def model_for(instrument):
    inst = (instrument or "accordion").lower()
    if inst not in MODELS:
        raise SystemExit(f"MODEL: MVSep has no model chosen for '{instrument}' here (known: {', '.join(sorted(MODELS))}). "
                         "Use --instrument with one of them, or give the stems yourself (--part/--backing or --minus).")
    return MODELS[inst]


def _fingerprint(path: Path):
    from .fp import content_id
    return content_id(path)


def _safe_name(name):
    base = Path(str(name).replace("\\", "/")).name
    if not base or base in (".", "..") or ":" in base:
        raise SystemExit("MVSep returned an unexpected file name")
    return base


MVSEP_STATUSES = {"waiting", "processing", "distributing", "merging", "done", "failed", "not_found"}


def _status_problem(g, http):
    """None if G is a well-formed /separation/get reply, else what is wrong with it (counted as an error)."""
    if not isinstance(g, dict) or not isinstance(g.get("status"), str):
        return f"an unexpected reply (HTTP {http})"
    st = g["status"]
    if st not in MVSEP_STATUSES:
        return f"an unknown job status {st[:40]!r} (HTTP {http})"
    if st == "done":
        d = g.get("data")
        files = d.get("files") if isinstance(d, dict) else None
        if not isinstance(files, list) or not files or not all(
                isinstance(f, dict) and isinstance(f.get("url") or f.get("link"), str) for f in files):
            return f"a 'done' reply without its result files (HTTP {http})"
    return None


def run_job(tok, sep_type, audio: Path, out: Path, fmt="2", log=print):
    """One MVSep job, resumable: out/job.json keeps the job id together with what was uploaded."""
    rq = _requests()
    out.mkdir(parents=True, exist_ok=True)
    jf, rf = out / "job.json", out / "result.json"
    key = {"sep_type": int(sep_type), "src": _fingerprint(audio), "fmt": fmt}
    job = json.loads(jf.read_text(encoding="utf-8")) if jf.exists() else None
    if job and {k: job.get(k) for k in key} != key:  # another input or model: start over
        log(f"  {out.name}: the input or the model changed, starting a new job")
        jf.unlink()
        rf.unlink(missing_ok=True)
        job = None
    if rf.exists():
        names = json.loads(rf.read_text(encoding="utf-8")).get("files", [])
        files = [out / n for n in names]
        if files and all(f.exists() for f in files):
            log(f"  {out.name}: already done")
            return files
    if job:
        h = job["hash"]
        log(f"  {out.name}: resuming the job on MVSep")
    else:
        _check_free_limits(tok, audio)
        log(f"  {out.name}: uploading {audio.name} ({audio.stat().st_size >> 20} MB)")
        try:
            with open(audio, "rb") as f:
                r = rq.post(f"{API}/separation/create", data={"api_token": tok, "sep_type": str(sep_type), "output_format": fmt},
                            files={"audiofile": ("audio" + audio.suffix, f)}, timeout=900)
            j = r.json()
        except Exception as e:  # noqa: BLE001
            raise SystemExit(f"could not send the job to MVSep ({_http_error(e)})")
        if not j.get("success"):
            hint = {401: " — the token was refused", 403: " — the token was refused", 413: " — the file is too big",
                    429: " — too many jobs (free accounts: one at a time, ~50 a day)"}.get(r.status_code, "")
            raise SystemExit(f"MVSep did not accept the job (HTTP {r.status_code}{hint}); see mvsep.com for your account")
        h = j["data"]["hash"]
        jf.write_text(json.dumps(dict(key, hash=h)), encoding="utf-8")
    last, t0, errors = None, time.time(), 0
    while True:
        if time.time() - t0 > POLL_MAX_HOURS * 3600:  # the job id stays saved in job.json
            raise SystemExit(f"MVSep has not finished the job after {POLL_MAX_HOURS} hours; run the same command "
                             "again later to resume waiting for it")
        why = None
        try:
            r = rq.get(f"{API}/separation/get", params={"hash": h}, timeout=60)
            g = r.json() if r.status_code < 500 else None
            if g is None:
                why = f"HTTP {r.status_code}"
            else:
                why = _status_problem(g, r.status_code)
        except Exception as e:  # noqa: BLE001
            why = _http_error(e)
        if why:  # a network problem or a service error: retry a bounded number of times in a row
            errors += 1
            if errors > 20:
                raise SystemExit(f"MVSep keeps failing ({why}); the job is saved: run the same command again "
                                 "later to resume")
            time.sleep(15)
            continue
        errors = 0
        st = g.get("status")
        if st != last:
            q = g.get("data", {}).get("queue_count") if isinstance(g.get("data"), dict) else None
            log(f"  {out.name}: {st}" + (f" (queue {q})" if q is not None else "") + f"  [{time.time() - t0:.0f} s]")
            last = st
        if st in ("done", "failed", "not_found"):
            break
        time.sleep(15)
    if st != "done":
        jf.unlink(missing_ok=True)
        raise SystemExit(f"MVSep job {st}; run the same command again to retry")
    names = []
    from urllib.parse import urlparse
    for fobj in g["data"]["files"]:
        url = fobj.get("url") or fobj.get("link") or ""
        u = urlparse(url)
        if u.scheme != "https" or not any(u.hostname == hst or (u.hostname or "").endswith("." + hst) for hst in DOWNLOAD_HOSTS):
            raise SystemExit("MVSep returned a download link outside mvsep.com; stopped")
        name = _safe_name(fobj.get("download") or u.path.rsplit("/", 1)[-1])
        dst = out / name
        part = dst.with_name(dst.name + ".part")
        with rq.get(url, stream=True, timeout=900) as d:
            d.raise_for_status()
            if d.url and urlparse(d.url).scheme != "https":
                raise SystemExit("MVSep download was redirected to a non-HTTPS address; stopped")
            with open(part, "wb") as w:
                for chunk in d.iter_content(1 << 20):
                    w.write(chunk)
        part.replace(dst)
        names.append(name)
        log(f"  {out.name}: downloaded {name}")
    rf.write_text(json.dumps({"files": names}, ensure_ascii=False), encoding="utf-8")  # no links kept
    return [out / n for n in names]


def _pick(files, stem):
    stem = stem.lower()
    hits = [f for f in files if f.stem.lower().endswith("_" + stem) or f.stem.lower().endswith(stem)]
    if not hits:
        raise SystemExit(f"no '{stem}' file in the MVSep result: {[f.name for f in files]}")
    return hits[0]


def _read(path, n=None):
    y, sr = sf.read(str(path), always_2d=True, dtype="float64")
    if y.shape[1] == 1:
        y = np.repeat(y, 2, axis=1)
    if n is not None:
        y = np.pad(y, ((0, max(0, n - len(y))), (0, 0)))[:n]
    return y, sr


def _lag(a, b, sr, max_ms=200):
    """samples by which b lags a (cross-correlation of the first 60 s, mono)."""
    n = min(len(a), len(b), sr * 60)
    if n < 2:
        return 0
    x, y = a[:n].mean(axis=1), b[:n].mean(axis=1)
    if np.sqrt(np.mean(x ** 2)) < 1e-6 or np.sqrt(np.mean(y ** 2)) < 1e-6:  # silence: nothing to align
        return 0
    m = min(int(sr * max_ms / 1000), n - 1)  # only lags that exist in a clip of n samples
    F = np.fft.rfft(x, 2 * n) * np.conj(np.fft.rfft(y, 2 * n))
    cc = np.fft.irfft(F, 2 * n)
    cc = np.concatenate([cc[2 * n - m:], cc[:m + 1]])  # lags -m..m
    return int(np.argmax(cc) - m) * -1


def _shift(y, lag):
    """y moved earlier by LAG samples (later if negative), zero-padded: nothing wraps around the ends."""
    out = np.zeros_like(y)
    if lag == 0:
        return y.copy()
    if abs(lag) >= len(y):
        return out
    if lag > 0:
        out[:-lag] = y[lag:]
    else:
        out[-lag:] = y[:lag]
    return out


def separate(source: Path, outdir: Path, instrument="accordion", passes=2, log=print):
    """-> (part.flac, backing.flac) in outdir (24-bit FLAC, 44.1 kHz stereo)."""
    tok = get_token()
    if not tok:
        raise SystemExit("NO_TOKEN: no MVSep API token saved: run `amt mvsep-token --ask` "
                         "(the user pastes it from https://mvsep.com/ru/full_api into a small window)")
    sep_type, stem = model_for(instrument)
    log(f"MVSep model {sep_type} ('{stem}'), {passes} pass(es)")
    work = outdir / "mvsep"
    work.mkdir(parents=True, exist_ok=True)
    src = work / "source.flac"
    srcinfo = work / "source.json"
    want = {"fp": _fingerprint(Path(source)), "conv": SOURCE_CONV}
    if src.exists() and (not srcinfo.exists() or json.loads(srcinfo.read_text(encoding="utf-8")) != want):
        # the recording or the conversion changed: convert it again (the jobs notice the new upload themselves)
        src.unlink()
    if not src.exists():
        # only the first audio stream: no cover art or other embedded pictures, no tags
        engines.run([engines.tools.require("ffmpeg"), "-v", "error", "-y", "-i", source, "-map", "0:a:0", "-vn",
                     "-map_metadata", "-1", "-ac", "2", "-ar", "44100", "-sample_fmt", "s16",
                     (work / "source.part.flac")])
        (work / "source.part.flac").replace(src)
        srcinfo.write_text(json.dumps(want), encoding="utf-8")
    orig, sr = _read(src)
    files = run_job(tok, sep_type, src, work / "pass1", log=log)
    p1, _ = _read(_pick(files, stem))
    lag = _lag(orig, p1, sr)
    if lag:
        log(f"  pass 1 output is shifted by {lag} samples: realigned")
        p1 = _shift(p1, lag)
    p1 = np.pad(p1, ((0, max(0, len(orig) - len(p1))), (0, 0)))[:len(orig)]
    part = p1
    if passes >= 2:
        rest = (orig - p1) * PASS2_GAIN
        rest_f = work / "pass2_input.flac"
        p2info = work / "pass2_input.json"
        p1fp = _fingerprint(_pick(files, stem))
        if rest_f.exists() and (not p2info.exists() or json.loads(p2info.read_text(encoding="utf-8")).get("fp") != p1fp):
            rest_f.unlink()
        if not rest_f.exists():
            sf.write(str(work / "pass2_input.part.flac"), np.clip(rest, -1, 1), sr, subtype="PCM_24")
            (work / "pass2_input.part.flac").replace(rest_f)
            p2info.write_text(json.dumps({"fp": p1fp}), encoding="utf-8")
        files2 = run_job(tok, sep_type, rest_f, work / "pass2", log=log)
        p2, _ = _read(_pick(files2, stem))
        lag2 = _lag(rest, p2, sr)
        if lag2:
            p2 = _shift(p2, lag2)
        p2 = np.pad(p2, ((0, max(0, len(orig) - len(p2))), (0, 0)))[:len(orig)] / PASS2_GAIN
        r1 = 20 * np.log10(np.sqrt(np.mean(p1 ** 2)) + 1e-12)
        r2 = 20 * np.log10(np.sqrt(np.mean(p2 ** 2)) + 1e-12)
        log(f"  pass 2 found a remainder {r1 - r2:.1f} dB below pass 1")
        part = p1 + p2
    backing = orig - part
    outdir.mkdir(parents=True, exist_ok=True)
    pf, bf = outdir / "part.flac", outdir / "backing.flac"
    peak = max(np.abs(part).max(), np.abs(backing).max(), 1e-9)
    g = min(1.0, 0.999 / peak)  # the same gain on both keeps part + backing = original (up to g)
    sf.write(str(pf), part * g, sr, subtype="PCM_24")
    sf.write(str(bf), backing * g, sr, subtype="PCM_24")
    for f in (pf, bf):
        engines.run([engines.tools.require("ffmpeg"), "-v", "error", "-y", "-i", f, "-b:a", "192k", f.with_suffix(".mp3")])
    log(f"wrote {pf.name}, {bf.name} (+ mp3 copies to listen to)" + (f"; common gain {20 * np.log10(g):.2f} dB" if g < 1 else ""))
    return pf, bf


def subtract_minus(plus: Path, minus: Path, outdir: Path, log=print):
    """part = plus - g * minus, after aligning the minus in time (cross-correlation) and level
    (least squares). Works only if the minus is the same recording/edit as the plus."""
    work = outdir / "minus_sub"
    work.mkdir(parents=True, exist_ok=True)
    pa, ma = work / "plus.wav", work / "minus.wav"
    for src, dst in ((plus, pa), (minus, ma)):
        engines.run([engines.tools.require("ffmpeg"), "-v", "error", "-y", "-i", src, "-map", "0:a:0", "-ac", "2",
                     "-ar", "44100", "-c:a", "pcm_f32le", dst])
    p, sr = _read(pa)
    m, _ = _read(ma)
    lag = _lag(p, m, sr, max_ms=3000)
    m = _shift(np.pad(m, ((0, max(0, len(p) - len(m))), (0, 0)))[:len(p)], lag)
    # level: least squares per half second, then the median over the segments where the part is quietest
    # (there the plus is the minus alone, so the ratio is exact; a global fit is biased by the part)
    seg = sr // 2
    gs, rr = [], []
    for i in range(0, len(p) - seg, seg):
        ps, ms = p[i:i + seg], m[i:i + seg]
        mm = float((ms * ms).sum())
        if mm < 1e-6:
            continue
        gi = float((ps * ms).sum() / mm)
        gs.append(gi)
        rr.append(float(((ps - gi * ms) ** 2).sum() / max(float((ps * ps).sum()), 1e-12)))
    if gs:
        order = np.argsort(rr)[:max(3, len(rr) // 5)]
        g = float(np.median(np.array(gs)[order]))
        quiet_rr = float(np.median(np.array(rr)[order]))
    else:
        quiet_rr = 1.0
        g = float((p * m).sum() / max((m * m).sum(), 1e-12))
    part = p - g * m
    # how well it cancels: residual of the backing in quiet-part regions is unknown, so compare levels
    res_db = 20 * np.log10(np.sqrt(np.mean(part ** 2)) / (np.sqrt(np.mean(p ** 2)) + 1e-12) + 1e-12)
    log(f"minus aligned: lag {lag} samples ({1000 * lag / sr:+.1f} ms), gain {g:.3f}; part level {res_db:.1f} dB vs the plus")
    # a good subtraction leaves nothing of the minus: the result does not correlate with it any more
    cm = float(np.corrcoef(part[:, 0][::7], m[:, 0][::7])[0, 1]) if len(part) > 100 else 0.0
    cp = float(np.corrcoef(p[:, 0][::7], m[:, 0][::7])[0, 1]) if len(part) > 100 else 1.0
    log(f"correlation with the minus: plus {cp:.2f} -> part {cm:.2f}; where the part rests, "
        f"{10 * np.log10(quiet_rr + 1e-12):.0f} dB is left")
    ok = abs(cm) < 0.2 and quiet_rr < 0.05
    if not ok:
        log("WARNING: the minus does not cancel the plus (a different recording or edit?): the 'part' still "
            "contains the backing. Use MVSep instead (amt separate without --minus).")
    pf, bf = outdir / "part.flac", outdir / "backing.flac"
    peak = max(np.abs(part).max(), np.abs(g * m).max(), 1e-9)
    k = min(1.0, 0.999 / peak)
    sf.write(str(pf), part * k, sr, subtype="PCM_24")
    sf.write(str(bf), g * m * k, sr, subtype="PCM_24")
    for f in (pf, bf):
        engines.run([engines.tools.require("ffmpeg"), "-v", "error", "-y", "-i", f, "-b:a", "192k", f.with_suffix(".mp3")])
    pa.unlink(missing_ok=True)
    ma.unlink(missing_ok=True)
    return pf, bf, ok
