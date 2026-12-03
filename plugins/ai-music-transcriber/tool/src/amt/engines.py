"""The detectors and external renderers, wrapped so every stage calls them the same way.

- CREPE pitch (torchcrepe, in-process)          -> npz: t, crepe_f0, crepe_conf
- tsumugi notes (anime-song/tsumugi, subprocess) -> MIDI
- tsumugi beat/chord/key/meter model on a MIDI   -> JSON
- ffmpeg, fluidsynth, LilyPond, MuseScore helpers
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from . import tools
from .paths import MAC, MODELS

SR16, HOP16 = 16000, 160  # CREPE: 10 ms hop


def device():
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if MAC and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def run(cmd, log=None, cwd=None, env=None, timeout=None):
    cmd = [str(c) for c in cmd]
    if log:
        with open(log, "w", encoding="utf-8", errors="replace") as fh:
            r = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=cwd, env=env, timeout=timeout)
        if r.returncode:
            tail = Path(log).read_text(encoding="utf-8", errors="replace")[-2000:]
            raise RuntimeError(f"command failed ({r.returncode}): {' '.join(cmd)[:200]}\n{tail}")
        return r
    r = subprocess.run(cmd, capture_output=True, cwd=cwd, env=env, timeout=timeout, encoding="utf-8",
                       errors="replace")
    if r.returncode:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(cmd)[:200]}\n{(r.stderr or r.stdout)[-2000:]}")
    return r


# --- audio conversion ----------------------------------------------------------------------------
def to_wav(src, dst, sr=44100, mono=True, start=None, duration=None, gain_db=None):
    cmd = [tools.require("ffmpeg"), "-v", "error", "-y"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", src]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    if mono:
        cmd += ["-ac", "1"]
    if gain_db:
        cmd += ["-af", f"volume={gain_db}dB"]
    cmd += ["-ar", str(sr), "-c:a", "pcm_s16le", dst]
    run(cmd)
    return Path(dst)


def duration_of(path):
    r = run([tools.require("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of",
             "default=nw=1:nk=1", path])
    return float(r.stdout.strip())


# --- CREPE -------------------------------------------------------------------------------------
def crepe_f0(wav, out_npz, fmin=60.0, fmax=2000.0, model="full", progress=True):
    """CREPE (Viterbi-decoded) f0 + periodicity at a 10 ms hop, chunked so long songs show progress."""
    import librosa
    import torch
    import torchcrepe
    y, _ = librosa.load(str(wav), sr=SR16, mono=True)
    dev = device()
    n = len(y) // HOP16 + 1
    chunk = SR16 * 30  # 30 s pieces (with 1 s overlap) keep memory flat on CPU
    f0s, pers = [], []
    t0 = time.time()
    pos = 0
    while pos < len(y):
        a, b = max(0, pos - SR16), min(len(y), pos + chunk + SR16)
        x = torch.tensor(y[a:b])[None].to(dev)
        f0, per = torchcrepe.predict(x, SR16, HOP16, fmin, fmax, model=model, batch_size=512, device=dev,
                                     return_periodicity=True, decoder=torchcrepe.decode.viterbi)
        per = torchcrepe.filter.median(per, 3)
        f0, per = f0[0].cpu().numpy(), per[0].cpu().numpy()
        lo = (pos - a) // HOP16
        hi = lo + min(chunk, len(y) - pos) // HOP16
        f0s.append(f0[lo:hi]), pers.append(per[lo:hi])
        pos += chunk
        if progress:
            print(f"  CREPE {min(pos, len(y)) / SR16:6.0f} / {len(y) / SR16:.0f} s  ({time.time() - t0:.0f} s)", flush=True)
    f0 = np.concatenate(f0s)
    per = np.concatenate(pers)
    f0 = np.resize(f0, n) if len(f0) != n else f0
    per = np.resize(per, n) if len(per) != n else per
    f0 = np.where(f0 > 0, f0, np.nan)
    np.savez(out_npz, t=np.arange(n) * HOP16 / SR16, crepe_f0=f0, crepe_conf=per)
    return out_npz


# --- tsumugi -----------------------------------------------------------------------------------
TSU_CKPT = {"default": "best_model.pth", "other_v1_5": "best_model_other_v1_5.pth"}


def _tsu_env():
    env = dict(os.environ)
    td = str(tools.require("tsumugi"))
    env["PYTHONPATH"] = td + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUTF8"] = "1"
    return env, td


def tsumugi_notes(wav44, out_mid, model="default", log=None):
    env, td = _tsu_env()
    ck = MODELS / "tsumugi" / TSU_CKPT[model]
    cmd = [sys.executable, "-m", "instrument_agnostic_amt.amt.cli.infer", "--checkpoint", ck,
           "--audio", Path(wav44).resolve(), "--output-midi", Path(out_mid).resolve(), "--device", device()]
    run(cmd, log=log, cwd=td, env=env)
    return out_mid


def tsumugi_beats(mid, out_json, log=None):
    """Beat / downbeat / meter / chord / key model run on a MIDI (tsumugi notes of the backing)."""
    env, td = _tsu_env()
    ck = MODELS / "tsumugi" / "best_beat_chord_key.pth"
    cmd = [sys.executable, "-m", "instrument_agnostic_amt.beat_chord.cli.infer", "--checkpoint", ck,
           "--midi_path", Path(mid).resolve(), "--output_path", Path(out_json).resolve(),
           "--disable_beat_mapped_midi", "--device", device()]
    run(cmd, log=log, cwd=td, env=env)
    return out_json


# --- basic-pitch (own Python 3.10 environment, see tool/voters/basic_pitch) ---------------------
def basic_pitch_csv(wav, out_csv, log=None):
    """basic-pitch note events (a second-voice voter). Returns None if it cannot run."""
    import shutil
    from .paths import DATA, TOOL
    proj = TOOL / "voters" / "basic_pitch"
    uv = os.environ.get("UV") or shutil.which("uv")
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(DATA / "venv-basic-pitch"), PYTHONUTF8="1",
               PYTHONIOENCODING="utf-8")
    env.pop("VIRTUAL_ENV", None)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "audio.wav"
        shutil.copy(wav, src)
        run([uv, "run", "--quiet", "--frozen", "--project", proj, "basic-pitch", "--save-note-events", td, src],
            log=log, env=env)
        shutil.copy(Path(td) / "audio_basic_pitch.csv", out_csv)
    return out_csv


# --- renderers ---------------------------------------------------------------------------------
def fluidsynth_render(mid, wav, sr=44100, gain=0.6):
    run([tools.require("fluidsynth"), "-ni", "-q", "-g", str(gain), "-r", str(sr), "-F", Path(wav), tools.require("soundfont"), Path(mid)])
    return wav


def lilypond(ly, outdir=None, formats=("pdf",), extra=()):
    ly = Path(ly)
    outdir = Path(outdir or ly.parent)
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = [tools.require("lilypond"), "-s"] + [f"--formats={f}" for f in formats] + list(extra)
    cmd += ["-o", outdir / ly.stem, ly]
    return run(cmd)


def musicxml2ly(xml, out_ly):
    cmd = tools.require("musicxml2ly") + ["--output", str(out_ly), str(xml)]
    run(cmd)
    return out_ly


def mscore_running():
    """True if a MuseScore window is open (its command line then hangs)."""
    names = ("MuseScore4.exe", "MuseScore5.exe", "MuseScoreStudio.exe", "mscore")
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, encoding="utf-8",
                                 errors="replace").stdout
        else:
            out = subprocess.run(["ps", "-axo", "comm"], capture_output=True, encoding="utf-8").stdout
    except Exception:  # noqa: BLE001
        return False
    return any(n.lower() in out.lower() for n in names)


def mscore(args, timeout=600):
    if mscore_running():
        raise RuntimeError("MUSESCORE_OPEN: MuseScore is open; its command line hangs while it runs. "
                           "Close MuseScore (save your work first) and try again.")
    env = dict(os.environ)
    return run([tools.require("mscore"), *args], env=env, timeout=timeout)
