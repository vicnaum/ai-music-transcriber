"""Machine-specific paths: external programs, fonts, the soundfont. The ONLY place that knows about
the machine (Windows, macOS, Linux); the programs come from amt.tools.

Every entry can be overridden with an environment variable (PLAYALONG_MSCORE, PLAYALONG_FFMPEG, ...,
PLAYALONG_FONT_DIR for the font folder). Otherwise the first existing candidate is used.
"""
import os
import platform
import shutil
from functools import lru_cache
from pathlib import Path

MAC = platform.system() == "Darwin"


def _pick(env, candidates, what, required=True):
    if os.environ.get(env):
        return os.environ[env]
    for c in candidates:
        if not c:
            continue
        p = shutil.which(c) if os.sep not in c else (c if Path(c).exists() else None)
        if p:
            return p
    if required:
        raise SystemExit(f"{what} not found (tried {', '.join(c for c in candidates if c)}); "
                         f"install it or set {env}")
    return None


def _tool(env, name, what):
    if os.environ.get(env):
        return os.environ[env]
    from .. import tools
    p = getattr(tools, name)()
    if not p:
        raise SystemExit(f"{what} not found: run `amt setup` (or set {env})")
    return str(p)


@lru_cache(None)
def mscore():
    """MuseScore 4 CLI."""
    return _tool("PLAYALONG_MSCORE", "mscore", "MuseScore 4")


def mscore_env():
    """Environment for MuseScore launches. Linux servers have no display: Qt's offscreen platform.
    (On a Mac every launch shows up in the Dock, which is why the engraver batches its work.)"""
    env = dict(os.environ)
    if platform.system() == "Linux":
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return env


@lru_cache(None)
def ffmpeg():
    """ffmpeg with libx264 + AAC."""
    return _tool("PLAYALONG_FFMPEG", "ffmpeg", "ffmpeg")


@lru_cache(None)
def ffprobe():
    return _tool("PLAYALONG_FFPROBE", "ffprobe", "ffprobe")


@lru_cache(None)
def fluidsynth():
    return _tool("PLAYALONG_FLUIDSYNTH", "fluidsynth", "fluidsynth")


@lru_cache(None)
def soundfont():
    """General MIDI soundfont for the synthesized part (MuseScore's MS Basic)."""
    return _tool("PLAYALONG_SOUNDFONT", "soundfont", "General MIDI soundfont (MS Basic.sf3)")


# fonts: logical name -> file names to look for, in order (macOS Supplemental names first,
# then the Debian/Ubuntu msttcorefonts names, then free fallbacks)
_WINFONTS = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")]
_FONT_DIRS = _WINFONTS + ["/System/Library/Fonts/Supplemental", "/Library/Fonts", "/System/Library/Fonts",
              "/usr/share/fonts/truetype/msttcorefonts", "/usr/share/fonts/truetype/dejavu",
              "/usr/share/fonts/truetype/freefont", "/usr/share/fonts/TTF"]
_FONTS = {
    "sans_bold": ["Arial Bold.ttf", "Arial_Bold.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"],
    "sans": ["Arial.ttf", "arial.ttf", "DejaVuSans.ttf"],
    "serif_bold": ["Georgia Bold.ttf", "Georgia_Bold.ttf", "georgiab.ttf", "DejaVuSerif-Bold.ttf"],
    # glyphs the fonts above lack: the arrow (Georgia), the flat sign (Arial and Georgia)
    # Windows has no Arial Unicode / DejaVu: Segoe UI Symbol has the arrow, flat, sharp, degree signs
    "symbols": ["Arial Unicode.ttf", "seguisym.ttf", "DejaVuSans.ttf", "FreeSerif.ttf"],
}


@lru_cache(None)
def font(name):
    """Path of a logical font ('sans_bold', 'sans', 'serif_bold', 'symbols')."""
    env = os.environ.get("PLAYALONG_FONT_" + name.upper())
    if env:
        return env
    dirs = ([os.environ["PLAYALONG_FONT_DIR"]] if os.environ.get("PLAYALONG_FONT_DIR") else []) + _FONT_DIRS
    for fname in _FONTS[name]:
        for d in dirs:
            p = Path(d) / fname
            if p.exists():
                return str(p)
    raise SystemExit(f"font {name!r} not found (looked for {_FONTS[name]} in {dirs}); "
                     f"set PLAYALONG_FONT_DIR or PLAYALONG_FONT_{name.upper()}")


def tool_fingerprint(path):
    """Cheap identity of an installed program (size + mtime of the binary), for cache keys:
    a MuseScore update invalidates cached engravings without launching MuseScore to ask."""
    try:
        st = os.stat(os.path.realpath(path))
        return f"{os.path.realpath(path)}:{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return str(path)
