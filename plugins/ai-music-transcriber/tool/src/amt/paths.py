"""Where things live: the plugin's own files, the persistent data folder, the songs folder."""
import json
import os
import sys
from pathlib import Path

TOOL = Path(os.environ.get("AMT_TOOL") or Path(__file__).resolve().parents[2])  # .../tool
PLUGIN = TOOL.parent
ASSETS = Path(__file__).resolve().parent / "assets"
WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"


def _default_data() -> Path:
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ai-music-transcriber"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "ai-music-transcriber"


DATA = Path(os.environ.get("AMT_DATA") or _default_data())
BIN = DATA / "programs"          # downloaded programs (ffmpeg, LilyPond, fluidsynth, tsumugi)
MODELS = DATA / "models"         # model weights downloaded at setup
SETTINGS = DATA / "settings.json"  # user settings: songs folder, program paths, MVSep token location
SECRETS = DATA / "secrets"       # API tokens (never inside the plugin or a song folder)


def settings() -> dict:
    if SETTINGS.exists():
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    return {}


def save_settings(**kv) -> dict:
    s = settings()
    s.update({k: v for k, v in kv.items() if v is not None})
    DATA.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    return s


def songs_dir() -> Path:
    s = settings().get("songs_dir")
    if s:
        return Path(s)
    return Path.home() / "Music" / "AI-transcriber"
