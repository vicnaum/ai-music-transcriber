#!/usr/bin/env python3
"""Launcher for the `amt` command line tool (standard library only).

Run it with uv, which also provides Python if the computer has none:

    uv run --no-project --python 3.12 <plugin>/tool/amt.py <command> [args]

It keeps the Python environment, model weights and downloaded programs in a data folder that
survives plugin updates, forces UTF-8 (Russian Windows), and runs `python -m amt` inside the
project's locked environment.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent


def data_dir() -> Path:
    if os.environ.get("AMT_DATA"):
        return Path(os.environ["AMT_DATA"])
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "ai-music-transcriber"


def torch_flavour(data: Path, argv: list) -> str:
    """'cu128' (NVIDIA GPU) or 'cpu'. Chosen once, saved in settings.json; `--torch X` overrides."""
    sfile = data / "settings.json"
    s = json.loads(sfile.read_text(encoding="utf-8")) if sfile.exists() else {}
    want = None
    if "--torch" in argv:
        i = argv.index("--torch")
        want = argv[i + 1] if i + 1 < len(argv) else "auto"
    if want is None and s.get("torch"):
        return s["torch"]
    if want in ("cpu", "cu128"):
        flav = want
    else:
        smi = shutil.which("nvidia-smi") or (os.name == "nt" and Path(r"C:\Windows\System32\nvidia-smi.exe").exists())
        flav = "cu128" if (smi and sys.platform != "darwin") else "cpu"
    s["torch"] = flav
    sfile.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    return flav


def main() -> int:
    data = data_dir()
    data.mkdir(parents=True, exist_ok=True)
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        print("uv not found. Install it: winget install --id astral-sh.uv -e  (then open a new terminal)")
        return 2
    env = dict(os.environ)
    env.update({
        "AMT_DATA": str(data),
        "AMT_TOOL": str(TOOL),
        "UV_PROJECT_ENVIRONMENT": str(data / "venv"),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
    })
    flav = torch_flavour(data, sys.argv[1:])
    env["AMT_TORCH"] = flav
    cmd = [uv, "run", "--quiet", "--frozen", "--extra", flav, "--project", str(TOOL),
           "python", "-m", "amt", *sys.argv[1:]]
    try:
        return subprocess.run(cmd, env=env).returncode
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
