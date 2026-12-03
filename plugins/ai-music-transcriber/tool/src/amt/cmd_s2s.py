"""amt s2s STAGE ARGS...: run one stem2score module directly (advanced use; the main commands wrap them).

Stages: analyze extract score review notation fromtext check roundtrip compare regress chords refdump
aipack lyimport feel merge audio mixplus video playalong_song tempomap serve
"""
import importlib
import inspect
import sys

STAGES = ("analyze extract score review notation fromtext check roundtrip compare regress chords refdump "
          "aipack lyimport feel merge audio mixplus video playalong_song tempomap serve").split()


def passthrough(argv):
    if not argv or argv[0] not in STAGES:
        print(__doc__)
        return 2
    stage, rest = argv[0], argv[1:]
    sys.argv = [f"amt s2s {stage}"] + rest
    m = importlib.import_module(f"amt.s2s.{stage}")
    if not hasattr(m, "main"):
        return 0  # a module-level script (serve) runs on import
    n = len(inspect.signature(m.main).parameters)
    return (m.main(*rest[:n]) if n else m.main()) or 0
