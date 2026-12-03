"""amt doctor / amt setup."""
import platform
import sys

from . import __version__, tools
from .paths import DATA, songs_dir


def add_args(p, name):
    if name == "setup":
        p.add_argument("--skip-musescore", action="store_true", help="do not install MuseScore")


def run(args):
    print(f"ai-music-transcriber {__version__} | Python {platform.python_version()} | {platform.platform()}")
    print(f"data folder:  {DATA}")
    print(f"songs folder: {songs_dir()}")
    if args._name == "setup":
        missing = tools.setup(skip_musescore=args.skip_musescore)
    else:
        missing = tools.check()
        try:
            import torch
            print(f"  ok       torch {torch.__version__} (threads {torch.get_num_threads()}, "
                  f"cuda {torch.cuda.is_available()})")
        except Exception as e:  # noqa: BLE001
            print(f"  MISSING  torch: {e}")
            missing.append("torch")
    print("ALL OK" if not missing else f"MISSING: {', '.join(missing)}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(run(None))
