"""External programs and model files: find them, or download them into the data folder.

Everything downloaded goes to DATA/programs or DATA/models (never into the plugin folder), pinned
to tested versions. A path set in settings.json ("programs": {"ffmpeg": "..."}) wins over all.
"""
import os
import shutil
import ssl
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from .paths import BIN, MAC, MODELS, WINDOWS, settings

EXE = ".exe" if WINDOWS else ""

# Pinned downloads (Windows). Licences: ffmpeg GPL (gyan.dev build), LilyPond GPL, FluidSynth LGPL,
# tsumugi MIT (code and weights, anime-song on GitHub / Hugging Face), Verovio LGPL, tempo-map (vicnaum,
# see NOTICE.md), Beat This MIT (code on PyPI, weights from the authors' JKU cloud).
FFMPEG_ZIP = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip"
LILYPOND_VER = "2.26.0"
LILYPOND_ZIP = (f"https://gitlab.com/api/v4/projects/lilypond%2Flilypond/packages/generic/lilypond/"
                f"{LILYPOND_VER}/lilypond-{LILYPOND_VER}-mingw-x86_64.zip")
FLUIDSYNTH_ZIP = "https://github.com/FluidSynth/fluidsynth/releases/download/v2.6.3/fluidsynth-v2.6.3-win10-x64-cpp11.zip"
TSUMUGI_COMMIT = "f97690a37ee22d6bad0074bd0723cf6587758002"
TSUMUGI_ZIP = f"https://github.com/anime-song/tsumugi/archive/{TSUMUGI_COMMIT}.zip"
TSUMUGI_HF_REV = "c6ee8a22626cd7185031ee71ce7cea27ec862781"  # pinned Hugging Face revision
TSUMUGI_HF = f"https://huggingface.co/anime-song/instrument_agnostic_amt/resolve/{TSUMUGI_HF_REV}"
TSUMUGI_CKPTS = ["best_model.pth", "best_model_other_v1_5.pth", "best_beat_chord_key.pth"]
# tempo-map (beat grid from audio; vicnaum/tempo-map) with the Beat This "small0" model (CPJKU, MIT code+weights)
TEMPOMAP_COMMIT = "86d8d4910eb6db486f721a81daf5b156851a86ee"
TEMPOMAP_ZIP = f"https://github.com/vicnaum/tempo-map/archive/{TEMPOMAP_COMMIT}.zip"
TEMPOMAP_TREE_SHA256 = "611763a5a6c8b3ec2368e919f5b0f269363d9f603e255e2058e8421acc3cd91c"
BEAT_THIS_CKPT = "beat_this-small0.ckpt"
BEAT_THIS_URL = "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/small0.ckpt"
# SHA-256 of every download (checked before use; the model files are loaded with torch.load, which can
# run code, so only these exact files are accepted)
SHA256 = {
    "ffmpeg-9.1-essentials_build.zip": "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd",
    "lilypond-2.26.0-mingw-x86_64.zip": "14ddddc233b469ef60d4ffc1c7f35520f15ac6b58e38cab458c60bdcc3af650c",
    "fluidsynth-v2.6.3-win10-x64-cpp11.zip": "5522023a247de0e7d27c7678733d5abe7a591ef3b5fa400a520b8b50e0ae3791",
    "best_model.pth": "ef752daf323314b9c36d8f7a41089661734627d3437aefbee211e7d130c3c80d",
    "best_model_other_v1_5.pth": "e836d5b30a29ad2301726aedb9ae348db927fbb4813359cdfb2e304ba3084501",
    "best_beat_chord_key.pth": "7a7e138d65bc574dfaa76a8c9a80b59ce867ce9b7fbba0fb4959728a1bdad105",
    "beat_this-small0.ckpt": "6074be2c4d490c5f6101fcc374a1ec72ae93456e23bb6019783b849f5dc7d47b",
    "verovio-toolkit-wasm.js": "1b2087ccc4b9580e248ae432bcd99161185ad5a50b051cb5b697a8fc4cb04a38",
}
# GitHub's source archives are not byte-stable over time: the tsumugi source is checked by a hash of
# its extracted Python files instead (tree_hash below)
TSUMUGI_TREE_SHA256 = "ee97dd2a2621519078533db023485809a74f7fcfdb5f8be5b84dee8ef282cfc2"
VEROVIO_JS = "https://www.verovio.org/javascript/5.6.0/verovio-toolkit-wasm.js"


INCOMPLETE = ".amt-incomplete"  # marker inside BIN/<name> while a fallback copy is still running


class Missing(RuntimeError):
    pass


def _override(name):
    p = settings().get("programs", {}).get(name)
    return Path(p) if p and Path(p).exists() else None


def _glob_first(root: Path, pattern: str):
    if not root.exists() or (root / INCOMPLETE).exists():  # a copy that never finished counts as missing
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
    p = BIN / "tsumugi" / f"tsumugi-{TSUMUGI_COMMIT}"
    return p if p.exists() and not (BIN / "tsumugi" / INCOMPLETE).exists() else None


def tempomap_dir():
    o = _override("tempo-map")
    if o:
        return o
    p = BIN / "tempo-map" / f"tempo-map-{TEMPOMAP_COMMIT}"
    return p if p.exists() and not (BIN / "tempo-map" / INCOMPLETE).exists() else None


def verovio_js():
    p = MODELS / "verovio-toolkit-wasm.js"
    return p if p.exists() else None


def require(name):
    p = {"ffmpeg": ffmpeg, "ffprobe": ffprobe, "lilypond": lilypond, "fluidsynth": fluidsynth,
         "mscore": mscore, "soundfont": soundfont, "tsumugi": tsumugi_dir, "musicxml2ly": musicxml2ly,
         "tempo-map": tempomap_dir,
         "verovio": verovio_js}[name]()
    if not p:
        raise Missing(f"{name} is not installed: run `amt setup`")
    return p


# --- installers --------------------------------------------------------------------------------
def _ssl_context():
    """The OS certificate store (Windows often lacks intermediates for Python's own store)."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:  # noqa: BLE001
        import certifi
        return ssl.create_default_context(cafile=certifi.where())


def download(url, dest: Path, name=None):
    """Download to DEST.part, check its SHA-256 (if pinned) and only then move it to DEST."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"  downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "ai-music-transcriber-setup"})
    with urllib.request.urlopen(req, timeout=60, context=_ssl_context()) as r, open(tmp, "wb") as fh:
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
    want = SHA256.get(name or dest.name)
    if want is not None:
        got = sha256_of(tmp)
        if got != want:
            tmp.unlink()
            raise SystemExit(f"CHECKSUM: {dest.name} is not the expected file (sha256 {got[:16]}…, expected "
                             f"{want[:16]}…); deleted. Try `amt setup` again; if it repeats, the download source changed.")
    os.replace(tmp, dest)
    return dest


def sha256_of(path: Path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path: Path, name=None):
    want = SHA256.get(name or path.name)
    if want is None:
        return
    got = sha256_of(path)
    if got != want:
        path.unlink()
        raise SystemExit(f"CHECKSUM: {path.name} is not the expected file (sha256 {got[:16]}…, expected {want[:16]}…); "
                         f"deleted. Try `amt setup` again; if it repeats, the download source changed.")


def checkpoint_ok(path: Path, rehash=False):
    """True if PATH is the exact pinned file (SHA256). The full hash is computed once and remembered in a
    PATH.verified stamp keyed by size and modification time, so later checks are instant."""
    path = Path(path)
    want = SHA256.get(path.name)
    if want is None or not path.exists():
        return False
    st = path.stat()
    stamp = path.with_name(path.name + ".verified")
    sig = f"{want} {st.st_size} {st.st_mtime_ns}"
    try:
        if not rehash and stamp.read_text(encoding="utf-8").strip() == sig:
            return True
    except OSError:
        pass
    if sha256_of(path) != want:
        stamp.unlink(missing_ok=True)
        return False
    stamp.write_text(sig + "\n", encoding="utf-8")
    return True


def require_checkpoint(path: Path):
    """A model file that is about to be loaded (torch.load can run code): only the pinned bytes pass."""
    if not checkpoint_ok(path):
        raise SystemExit(f"CHECKSUM: the model file {Path(path).name} is missing or not the expected file; "
                         "run `amt setup` again (it downloads it afresh)")
    return path


def tree_hash(root: Path):
    """sha256 over the relative paths and contents of every .py file under root (sorted)."""
    import hashlib
    h = hashlib.sha256()
    for f in sorted(p for p in root.rglob("*.py")):
        h.update(f.relative_to(root).as_posix().encode())
        h.update(b"\0")
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
        h.update(b"\0")
    return h.hexdigest()


def unzip(zpath: Path, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(dest)


def install_zip(name, url, check_tree=None):
    """Download (verified), extract into a staging folder, optionally verify the tree, then publish
    atomically as BIN/NAME: a half-extracted or unverified copy is never where the locators look."""
    import shutil as _sh
    root = BIN / name
    z = BIN / "_downloads" / url.rsplit("/", 1)[-1]
    if z.exists():
        verify(z)
    else:
        download(url, z)
    stage = BIN / "_staging" / name
    if stage.exists():
        _sh.rmtree(stage)
    try:
        unzip(z, stage)
        if check_tree:
            check_tree(stage)
    except (Exception, SystemExit):
        # a damaged or rejected archive must not be unpacked again on the next try: fetch fresh bytes then
        z.unlink(missing_ok=True)
        _sh.rmtree(stage, ignore_errors=True)
        raise
    if root.exists():
        _sh.rmtree(root)
    _publish_dir(stage, root)
    z.unlink()


def _publish_dir(stage, root):
    """Rename STAGE to ROOT. On Windows an antivirus scanning the new .exe files can block the rename for
    a while: retry, and in the end copy instead. During the copy ROOT holds an INCOMPLETE marker, so an
    interrupted copy is never taken for an installed program (the next setup replaces it)."""
    import shutil as _sh
    import time as _t
    for _ in range(20):
        try:
            os.replace(stage, root)
            return
        except PermissionError:
            _t.sleep(1.5)
    root.mkdir(parents=True, exist_ok=True)
    (root / INCOMPLETE).write_text("copy in progress\n", encoding="utf-8")
    _sh.copytree(stage, root, dirs_exist_ok=True)
    (root / INCOMPLETE).unlink()
    _sh.rmtree(stage, ignore_errors=True)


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
        ("tsumugi weights", all(checkpoint_ok(MODELS / "tsumugi" / c) for c in TSUMUGI_CKPTS) or None, None),
        ("tempo-map", tempomap_dir(), None),
        ("Beat This weights", checkpoint_ok(MODELS / "beat_this" / BEAT_THIS_CKPT) or None, None),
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
    def _tree_ok(prefix, want):
        def check(stage):
            tops = list(stage.glob(f"{prefix}-*"))
            th = tree_hash(tops[0]) if len(tops) == 1 else "missing"
            if th != want:
                raise SystemExit(f"CHECKSUM: the {prefix} source is not the expected version ({th[:16]}…); not installed")
        return check
    if not tsumugi_dir():
        install_zip("tsumugi", TSUMUGI_ZIP, check_tree=_tree_ok("tsumugi", TSUMUGI_TREE_SHA256))
    if not tempomap_dir():  # a GitHub source archive: no git needed
        install_zip("tempo-map", TEMPOMAP_ZIP, check_tree=_tree_ok("tempo-map", TEMPOMAP_TREE_SHA256))
    ckpts = [(MODELS / "tsumugi" / c, f"{TSUMUGI_HF}/{c}?download=true") for c in TSUMUGI_CKPTS]
    ckpts.append((MODELS / "beat_this" / BEAT_THIS_CKPT, BEAT_THIS_URL))
    for dest, url in ckpts:
        c = dest.name
        if dest.exists() and not checkpoint_ok(dest, rehash=True):  # full hash once per setup run
            print(f"  {c} is not the expected file: downloading it again")
            os.replace(dest, dest.with_name(dest.name + ".bad"))
        if not dest.exists():
            download(url, dest)
            checkpoint_ok(dest)  # remember the verified hash
    if not verovio_js():
        download(VEROVIO_JS, MODELS / "verovio-toolkit-wasm.js")
    return check()


if __name__ == "__main__":
    sys.exit(1 if setup() else 0)
