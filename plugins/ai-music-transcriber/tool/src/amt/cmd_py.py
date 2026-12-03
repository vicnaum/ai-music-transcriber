"""amt py SCRIPT.py [ARGS]: run a Python script inside the tool's environment (numpy, librosa, music21,
pretty_midi, soundfile, matplotlib, torch are installed), with the amt package importable."""
import runpy
import sys


def passthrough(argv):
    if not argv:
        print(__doc__)
        return 2
    sys.argv = list(argv)
    runpy.run_path(argv[0], run_name="__main__")
    return 0
