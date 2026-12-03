"""External programs and model files: find them, or download them into the data folder.

Everything downloaded goes to DATA/programs or DATA/models (never into the plugin folder), pinned
to tested versions. A path set in settings.json ("programs": {"ffmpeg": "..."}) wins over all.
"""
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from .paths import BIN, MAC, MODELS, WINDOWS, settings

EXE = ".exe" if WINDOWS else ""

# Pinned downloads (Windows). Licences: ffmpeg GPL (gyan.dev build), LilyPond GPL, FluidSynth LGPL,
# tsumugi MIT (code and weights, anime-song on GitHub / Hugging Face), Verovio LGPL.
FFMPEG_ZIP = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip"
LILYPOND_VER = "2.26.0"
LILYPOND_ZIP = (f"https://gitlab.com/api/v4/projects/lilypond%2Flilypond/packages/generic/lilypond/"
                f"{LILYPOND_VER}/lilypond-{LILYPOND_VER}-mingw-x86_64.zip")
FLUIDSYNTH_ZIP = "https://github.com/FluidSynth/fluidsynth/releases/download/v2.6.3/fluidsynth-v2.6.3-win10-x64-cpp11.zip"
TSUMUGI_COMMIT = "f97690a37ee22d6bad0074bd0723cf6587758002"
TSUMUGI_ZIP = f"https://github.com/anime-song/tsumugi/archive/{TSUMUGI_COMMIT}.zip"
TSUMUGI_HF = "https://huggingface.co/anime-song/instrument_agnostic_amt/resolve/main"
TSUMUGI_CKPTS = ["best_model.pth", "best_model_other_v1_5.pth", "best_beat_chord_key.pth"]
VEROVIO_JS = "https://www.verovio.org/javascript/5.6.0/verovio-toolkit-wasm.js"


class Missing(RuntimeError):
    pass


def _override(name):
    p = settings().get("programs", {}).get(name)
    return Path(p) if p and Path(p).exists() else None


def _glob_first(root: Path, pattern: str):
    if not root.exists():
        return None
    hits = sorted(root.glob(pattern))
    return hits[0] if hits else None


def _which(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return Path(p)
    return None


# --- locators ----------------------------------------------------------------------------------
def ffmpeg():
    return (_override("ffmpeg") or _glob_first(BIN / "ffmpeg", f"*/bin/ffmpeg{EXE}") or _which("ffmpeg"))


def ffprobe():
    return (_override("ffprobe") or _glob_first(BIN / "ffmpeg", f"*/bin/ffprobe{EXE}") or _which("ffprobe"))


def lilypond():
    return (_override("lilypond") or _glob_first(BIN / "lilypond", f"*/bin/lilypond{EXE}") or _which("lilypond"))


def musicxml2ly():
    """Command list to run musicxml2ly (on Windows it is a Python script run by LilyPond's Python)."""
    o = _override("musicxml2ly")
    if o:
        return [str(o)]
    ly = lilypond()
    if ly is not None:
        b = ly.parent
        for script in (b / "musicxml2ly.py", b / "musicxml2ly"):
            if script.exists():
                py = b / f"python{EXE}"
                if WINDOWS and py.exists():
                    return [str(py), str(script)]
                if not WINDOWS:
                    return [str(script)]
    w = _which("musicxml2ly")
    return [str(w)] if w else None


def fluidsynth():
    return (_override("fluidsynth") or _glob_first(BIN / "fluidsynth", f"**/bin/fluidsynth{EXE}")
            or _which("fluidsynth"))


def mscore():
    o = _override("mscore")
    if o:
        return o
    if WINDOWS:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
            for v in ("MuseScore 4", "MuseScore Studio 4", "MuseScore 5"):
                for exe in ("MuseScore4.exe", "MuseScore5.exe", "MuseScoreStudio.exe"):
                    p = Path(base, v, "bin", exe)
                    if p.exists():
                        return p
    if MAC:
        for p in (Path("/Applications/MuseScore 4.app/Contents/MacOS/mscore"),
                  Path("/Applications/MuseScore Studio 4.app/Contents/MacOS/mscore")):
            if p.exists():
                return p
    return _which("mscore4portable", "mscore", "musescore", "MuseScore4")


def soundfont():
    """A General MIDI soundfont: MuseScore's MS Basic.sf3 (MIT licence)."""
    o = _override("soundfont")
    if o:
        return o
    ms = mscore()
    cands = []
    if ms is not None:
        cands += [ms.parent.parent / "sound" / "MS Basic.sf3",                 # Windows: <MuseScore>/sound
                  ms.parent.parent / "Resources" / "sound" / "MS Basic.sf3"]   # macOS app bundle
    cands += [Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"), Path("/usr/share/soundfonts/default.sf2")]
    for c in cands:
        if c.exists():
            return c
    return None


def tsumugi_dir():
    o = _override("tsumugi")
    if o:
        return o
    return _glob_first(BIN / "tsumugi", "tsumugi-*")


def verovio_js():
    p = MODELS / "verovio-toolkit-wasm.js"
    return p if p.exists() else None


def require(name):
    p = {"ffmpeg": ffmpeg, "ffprobe": ffprobe, "lilypond": lilypond, "fluidsynth": fluidsynth,
         "mscore": mscore, "soundfont": soundfont, "tsumugi": tsumugi_dir, "musicxml2ly": musicxml2ly,
         "verovio": verovio_js}[name]()
    if not p:
        raise Missing(f"{name} is not installed: run `amt setup`")
    return p


# --- installers --------------------------------------------------------------------------------
def download(url, dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"  downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "ai-music-transcriber-setup"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, -1
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            done += len(chunk)
            pct = int(done * 100 / total) if total else -1
            if pct // 10 != last // 10:
                print(f"    {done >> 20} MB" + (f" ({pct}%)" if total else ""), flush=True)
                last = pct
    os.replace(tmp, dest)
    return dest


def unzip(zpath: Path, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(dest)


def install_zip(name, url):
    root = BIN / name
    z = BIN / "_downloads" / url.rsplit("/", 1)[-1]
    if not z.exists():
        download(url, z)
    unzip(z, root)
    z.unlink()


def run_quiet(cmd, timeout=60):
    try:
        r = subprocess.run([str(c) for c in cmd], capture_output=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return (r.stdout or r.stderr or "").strip().splitlines()[0] if (r.stdout or r.stderr) else ""
    except Exception as e:  # noqa: BLE001
        return f"ERROR {e}"


def check(verbose=True):
    """Report every dependency; returns the list of missing ones."""
    rows = [
        ("ffmpeg", ffmpeg(), lambda p: run_quiet([p, "-version"])),
        ("ffprobe", ffprobe(), None),
        ("lilypond", lilypond(), lambda p: run_quiet([p, "--version"])),
        ("musicxml2ly", musicxml2ly(), None),
        ("fluidsynth", fluidsynth(), lambda p: run_quiet([p, "--version"])),
        ("mscore", mscore(), None),
        ("soundfont", soundfont(), None),
        ("tsumugi", tsumugi_dir(), None),
        ("tsumugi weights", all((MODELS / "tsumugi" / c).exists() for c in TSUMUGI_CKPTS) or None, None),
        ("verovio", verovio_js(), None),
    ]
    missing = []
    for name, p, ver in rows:
        if not p:
            missing.append(name)
            if verbose:
                print(f"  MISSING  {name}")
        elif verbose:
            info = ver(p) if ver else ""
            shown = p if not isinstance(p, bool) else "ok"
            print(f"  ok       {name}: {shown}  {info[:70]}")
    return missing


def setup(skip_musescore=False):
    """Install what is missing. Windows: downloads pinned zips; other systems: says what to install."""
    BIN.mkdir(parents=True, exist_ok=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        if not ffmpeg():
            install_zip("ffmpeg", FFMPEG_ZIP)
        if not lilypond():
            install_zip("lilypond", LILYPOND_ZIP)
        if not fluidsynth():
            install_zip("fluidsynth", FLUIDSYNTH_ZIP)
        if not mscore() and not skip_musescore:
            print("  installing MuseScore 4 with winget (a Windows dialog may ask for permission)")
            subprocess.run(["winget", "install", "--id", "Musescore.Musescore", "-e",
                            "--accept-source-agreements", "--accept-package-agreements"])
    else:
        need = [n for n, f in (("ffmpeg", ffmpeg), ("lilypond", lilypond), ("fluidsynth", fluidsynth)) if not f()]
        if need:
            print("  please install:", " ".join(need), "(macOS: brew install " + " ".join(need) + ")")
        if not mscore():
            print("  please install MuseScore 4 from https://musescore.org")
    if not tsumugi_dir():
        install_zip("tsumugi", TSUMUGI_ZIP)
    for c in TSUMUGI_CKPTS:
        dest = MODELS / "tsumugi" / c
        if not dest.exists():
            download(f"{TSUMUGI_HF}/{c}?download=true", dest)
    if not verovio_js():
        download(VEROVIO_JS, MODELS / "verovio-toolkit-wasm.js")
    return check()


if __name__ == "__main__":
    sys.exit(1 if setup() else 0)
