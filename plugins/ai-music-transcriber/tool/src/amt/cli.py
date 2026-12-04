"""`amt` command line: one entry point for every step of the pipeline.

    amt doctor                 what is installed, where the data folder is
    amt setup                  download and install everything missing
    amt <command> --help       help for one command
"""
import argparse
import importlib
import sys

from . import __version__

# command -> (module, help). Each module has add_args(parser, command_name) and run(args).
COMMANDS = {
    "doctor": ("amt.cmd_doctor", "show what is installed"),
    "setup": ("amt.cmd_doctor", "install programs and model weights"),
    "selftest": ("amt.cmd_selftest", "run every program once on a synthetic 10 s song"),
    "mvsep-token": ("amt.cmd_song", "save / check the MVSep API token"),
    "new": ("amt.cmd_song", "start a song folder from a recording"),
    "status": ("amt.cmd_song", "which steps are done, what is next"),
    "separate": ("amt.cmd_song", "MVSep two-pass separation -> stems/part + backing"),
    "grid": ("amt.cmd_song", "beat grid from the backing (+ click-track check)"),
    "chords": ("amt.cmd_song", "chords per bar from the backing"),
    "draft": ("amt.cmd_song", "automatic score (stem2score); long on a CPU"),
    "refs": ("amt.cmd_song", "add reference scores; convert to LilyPond + text"),
    "kit": ("amt.cmd_song", "prepare the AI transcriber's folder and brief"),
    "import": ("amt.cmd_song", "the transcriber's LilyPond -> score (MusicXML, MuseScore, feel)"),
    "open": ("amt.cmd_song", "open the score in MuseScore"),
    "plus": ("amt.cmd_song", "MuseScore playback of the score over the backing -> plus track"),
    "video": ("amt.cmd_song", "play-along videos (minus + plus) and the printable PDF"),
    "video-bar": ("amt.cmd_song", "a time in a video -> its bar (video and score bar numbers)"),
    "review": ("amt.cmd_song", "optional bar-by-bar review page in the browser"),
}
PASSTHROUGH = {"s2s": "amt.cmd_s2s", "playalong": "amt.playalong.cli", "tool": "amt.kit.commands", "py": "amt.cmd_py"}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in PASSTHROUGH:  # these hand their arguments to the module untouched
        return importlib.import_module(PASSTHROUGH[argv[0]]).passthrough(argv[1:]) or 0
    ap = argparse.ArgumentParser(prog="amt", description=f"ai-music-transcriber tools {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, (mod, hlp) in COMMANDS.items():
        p = sub.add_parser(name, help=hlp)
        p.set_defaults(_mod=mod, _name=name)
        m = importlib.import_module(mod)
        if hasattr(m, "add_args"):
            m.add_args(p, name)
    args = ap.parse_args(argv)
    m = importlib.import_module(args._mod)
    return m.run(args) or 0
