"""Audio for checking: render a MIDI (with its tempo map and velocities) with fluidsynth, level-match
it to the stem, and write mp3s on the song clock (sample 0 = stem sample 0).

usage: python -m stem2score.audio SONG.json MIDI OUT.mp3 [--stem-copy OUT_STEM.mp3]
"""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from ..tools import require



def render(midi, stem_path, out_mp3, soundfont=None, gain=0.6):
    soundfont = soundfont or str(require("soundfont"))
    stem, sr = sf.read(stem_path, always_2d=True)
    stem = stem.mean(axis=1)
    with tempfile.TemporaryDirectory() as td:
        w = str(Path(td) / "r.wav")
        subprocess.run([str(require("fluidsynth")), "-ni", "-q", "-g", str(gain), "-r", str(sr), "-F", w, soundfont, str(midi)], check=True)
        r, _ = sf.read(w, always_2d=True)
    r = r.mean(axis=1)
    r = np.pad(r, (0, max(0, len(stem) - len(r))))[:len(stem)]
    r *= np.sqrt(np.mean(stem ** 2)) / (np.sqrt(np.mean(r ** 2)) + 1e-9)
    write_mp3(r, sr, out_mp3)


def write_mp3(x, sr, out):
    x = x * (0.89 / max(1e-9, np.abs(x).max()))
    ch = 1 if x.ndim == 1 else x.shape[1]
    subprocess.run([str(require("ffmpeg")), "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", str(ch), "-i", "-",
                    "-b:a", "160k", str(out)], input=x.astype(np.float32).tobytes(), check=True)


def stem_mp3(stem_path, out):
    stem, sr = sf.read(stem_path, always_2d=True)
    write_mp3(stem.mean(axis=1), sr, out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("midi")
    ap.add_argument("out")
    a = ap.parse_args()
    from .grid import load_config
    cfg = load_config(a.song)
    render(a.midi, cfg["stem"], a.out)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
