"""The detectors and external renderers, wrapped so every stage calls them the same way.

- CREPE pitch (torchcrepe, in-process)          -> npz: t, crepe_f0, crepe_conf
- tsumugi notes (anime-song/tsumugi, subprocess) -> MIDI
- tsumugi beat/chord/key/meter model on a MIDI   -> JSON
- tempo-map (Beat This) beats/downbeats/meter     -> JSON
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
    ck = tools.require_checkpoint(MODELS / "tsumugi" / TSU_CKPT[model])
    cmd = [sys.executable, "-m", "instrument_agnostic_amt.amt.cli.infer", "--checkpoint", ck,
           "--audio", Path(wav44).resolve(), "--output-midi", Path(out_mid).resolve(), "--device", device()]
    run(cmd, log=log, cwd=td, env=env)
    return out_mid


def tsumugi_beats(mid, out_json, log=None):
    """Beat / downbeat / meter / chord / key model run on a MIDI (tsumugi notes of the backing)."""
    env, td = _tsu_env()
    ck = tools.require_checkpoint(MODELS / "tsumugi" / "best_beat_chord_key.pth")
    cmd = [sys.executable, "-m", "instrument_agnostic_amt.beat_chord.cli.infer", "--checkpoint", ck,
           "--midi_path", Path(mid).resolve(), "--output_path", Path(out_json).resolve(),
           "--disable_beat_mapped_midi", "--device", device()]
    run(cmd, log=log, cwd=td, env=env)
    return out_json


# --- tempo-map (Beat This on the audio) ------------------------------------------------------------
def tempo_map(wav, out_json, decoder="structured", mode="events", log=None, extra=()):
    """Beats / downbeats / meter straight from the audio: tempo-map (vicnaum) with the Beat This small0
    model on the CPU and one of tempo-map's decoders. Runs offline on the pinned checkpoint."""
    td = tools.require("tempo-map")
    ck = tools.require_checkpoint(MODELS / "beat_this" / tools.BEAT_THIS_CKPT)
    # tempo_map reads its own version from package metadata: the source archive is run from src/ without
    # installing it, so give it a minimal one there
    meta = Path(td) / "src" / "tempo_map-0.0.0+source.dist-info" / "METADATA"
    if not meta.exists():
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(f"Metadata-Version: 2.1\nName: tempo-map\nVersion: 0.0.0+{tools.TEMPOMAP_COMMIT[:12]}\n",
                        encoding="utf-8")
    env = dict(os.environ, PYTHONUTF8="1")
    env["PYTHONPATH"] = str(Path(td) / "src") + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-m", "tempo_map.cli", "analyze", Path(wav).resolve(), "--model", ck, "--offline",
           "--mode", mode, "--decoder", decoder, "--output", Path(out_json).resolve(), *extra]
    run(cmd, log=log, env=env)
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


def lilypond(ly, outdir=None, formats=("pdf",), extra=(), show_warnings=True):
    """Compile a LilyPond file (after the Scheme guard). LilyPond's warnings (bar checks!) are printed and
    returned as r.warnings."""
    ly = Path(ly)
    check_lilypond_source(ly)
    outdir = Path(outdir or ly.parent)
    outdir.mkdir(parents=True, exist_ok=True)
    cmd = [tools.require("lilypond"), "-dno-point-and-click"] + [f"--formats={f}" for f in formats] + list(extra)
    cmd += ["-o", outdir / ly.stem, ly]
    r = run(cmd)
    r.warnings = lilypond_warnings(r.stderr or "")
    if show_warnings and r.warnings:
        print(f"LilyPond warnings in {ly.name} ({len(r.warnings)}):")
        for w in r.warnings[:40]:
            print("  " + w)
        if len(r.warnings) > 40:
            print(f"  … and {len(r.warnings) - 40} more")
    return r


def lilypond_warnings(log):
    """'file.ly:12:5: warning: barcheck failed at: 1/4' lines (+ the source line LilyPond quotes after it)."""
    lines = log.splitlines()
    out = []
    for i, ln in enumerate(lines):
        if "warning:" in ln or "error:" in ln:
            src = lines[i + 1].strip() if i + 1 < len(lines) else ""
            w = ln.strip() + (f"   [{src[:80]}]" if src and ":" not in src[:12] else "")
            if w not in out:  # LilyPond repeats a warning for each output (layout, midi)
                out.append(w)
    return out


# --- the LilyPond Scheme guard -------------------------------------------------------------------
# LilyPond runs embedded Scheme (Guile) with the user's rights. The scores come from the user's own AI
# agent, so this is a guard against accidents and confused agents, not a sandbox: Scheme code that can
# run programs, touch files, read the environment or load more code is refused before compiling.
SCHEME_DENY = {
    "system", "system*", "open-pipe", "open-pipe*", "open-input-pipe", "open-output-pipe", "popen", "close-pipe",
    "open", "open-file", "open-input-file", "open-output-file", "call-with-input-file", "call-with-output-file",
    "with-input-from-file", "with-output-to-file", "with-error-to-file", "open-fdes", "delete-file", "rename-file",
    "copy-file", "link", "symlink", "mkdir", "rmdir", "chdir", "chmod", "chown", "utime", "truncate-file",
    "opendir", "readdir", "getenv", "setenv", "putenv", "unsetenv", "environ", "primitive-load",
    "primitive-load-path", "load", "load-from-path", "load-compiled", "include", "include-from-path",
    "primitive-eval", "eval", "eval-string", "local-eval", "compile", "use-modules", "resolve-module",
    "resolve-interface", "module-ref", "module-variable", "@", "@@", "define-module", "fork", "primitive-fork",
    "execl", "execlp", "execle", "spawn", "kill", "exit", "primitive-exit", "dynamic-link", "load-extension",
    "ly:gulp-file", "ly:gulp-file-utf8", "ly:system", "ly:parser-include-string", "ly:parse-file",
    "ly:parse-string-expression", "ly:set-option", "ly:add-option", "ly:command-line-options",
    "ly:outputter-dump-string", "ly:outputter-dump-stencil",
}
LY_INCLUDE_OK = {"english.ly", "deutsch.ly", "italiano.ly", "nederlands.ly", "espanol.ly", "francais.ly",
                 "norsk.ly", "suomi.ly", "svenska.ly", "vlaams.ly", "catalan.ly", "portugues.ly", "articulate.ly",
                 "predefined-guitar-fretboards.ly"}


def _strip_ly_comments(text):
    """LilyPond text with %{ block %} and % line comments blanked (strings kept; newlines kept)."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':  # a LilyPond string: copy it whole
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("%{", i):
            j = text.find("%}", i + 2)
            j = n if j < 0 else j + 2
            out.append(re_newlines(text[i:j]))
            i = j
        elif c == "%":
            j = text.find("\n", i)
            j = n if j < 0 else j
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def re_newlines(s):
    return "\n" * s.count("\n")


def _scheme_chunks(text):
    """(start offset, Scheme source) of every #(...), $(...), #'(...), #`(...), #@(...) expression."""
    import re as _re
    for m in _re.finditer(r"[#$][@'`,]*\(", text):
        i = m.end() - 1
        depth, j, n = 0, i, len(text)
        while j < n:
            c = text[j]
            if c == '"':
                j += 1
                while j < n and text[j] != '"':
                    j += 2 if text[j] == "\\" else 1
            elif c == ";":
                k = text.find("\n", j)
                j = n if k < 0 else k
                continue
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        yield m.start(), text[i:j + 1]


def _scheme_symbols(src):
    import re as _re
    src = _re.sub(r'"(?:\\.|[^"\\])*"', " ", src)      # strings
    src = _re.sub(r"#\|.*?\|#", " ", src, flags=_re.S)  # block comments
    src = _re.sub(r";[^\n]*", " ", src)                 # line comments
    return _re.findall(r"[^\s()\[\]\"';`,#]+|@@?", src)


def check_lilypond_source(ly):
    """Refuse a LilyPond file whose Scheme could run programs, touch files or load code (see SCHEME_DENY),
    or that includes other files (except LilyPond's own language files). Raises SystemExit UNSAFE_LY."""
    ly = Path(ly)
    text = _strip_ly_comments(ly.read_text(encoding="utf-8", errors="replace"))
    import re as _re

    def line_of(pos):
        return text.count("\n", 0, pos) + 1
    problems = []
    for pos, chunk in _scheme_chunks(text):
        bad = sorted({s for s in _scheme_symbols(chunk) if s in SCHEME_DENY})
        if bad:
            problems.append(f"line {line_of(pos)}: Scheme uses {', '.join(bad)}")
    for m in _re.finditer(r"\\include\s*\"([^\"]*)\"", text):
        name = m.group(1)
        if name not in LY_INCLUDE_OK or (ly.parent / name).exists():
            problems.append(f"line {line_of(m.start())}: \\include \"{name}\"")
    for m in _re.finditer(r"\\include(?!\s*\")", text):
        problems.append(f"line {line_of(m.start())}: \\include without a plain file name")
    if problems:
        raise SystemExit(f"UNSAFE_LY: {ly.name} was not compiled: it contains code that could run programs, touch "
                         "files or load other files, which a score must not do:\n  " + "\n  ".join(problems[:10])
                         + "\nRemove it (plain notation, overrides and markup are fine) and try again.")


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
