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
}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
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
