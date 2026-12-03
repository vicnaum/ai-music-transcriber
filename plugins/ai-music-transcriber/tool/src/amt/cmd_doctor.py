"""amt doctor / amt setup."""
import os
import platform
import sys

from . import __version__, tools
from .paths import DATA, songs_dir


def add_args(p, name):
    if name == "setup":
        p.add_argument("--skip-musescore", action="store_true", help="do not install MuseScore")
        p.add_argument("--torch", choices=["auto", "cpu", "cu128"], default=None,
                       help="PyTorch build (the launcher handles it): auto = NVIDIA GPU if nvidia-smi exists")


def run(args):
    print(f"ai-music-transcriber {__version__} | Python {platform.python_version()} | {platform.platform()}")
    print(f"data folder:  {DATA}")
    print(f"songs folder: {songs_dir()}")
    missing = tools.setup(skip_musescore=args.skip_musescore) if args._name == "setup" else tools.check()
    flav = os.environ.get("AMT_TORCH", "?")
    try:
        import torch
        cuda = torch.cuda.is_available()
        gpu = f", GPU {torch.cuda.get_device_name(0)}" if cuda else ""
        print(f"  ok       torch {torch.__version__} (build {flav}, CPU threads {torch.get_num_threads()}, "
              f"CUDA {cuda}{gpu})")
        if flav == "cu128" and not cuda:
            print("  WARNING  an NVIDIA GPU was found but CUDA does not work: update the NVIDIA driver "
                  "(570 or newer), or run `amt setup --torch cpu`. Everything still works on the CPU, slower.")
        mps = sys.platform == "darwin" and torch.backends.mps.is_available()
        print(f"  compute: {'GPU (CUDA)' if cuda else ('Apple GPU (MPS)' if mps else 'CPU')}")
    except Exception as e:  # noqa: BLE001
        print(f"  MISSING  torch: {e}")
        missing.append("torch")
    print("ALL OK" if not missing else f"MISSING: {', '.join(missing)}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(run(None))
