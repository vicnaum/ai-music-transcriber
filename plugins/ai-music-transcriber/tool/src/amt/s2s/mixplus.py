"""'plus' check mix: backing track + a score rendering (e.g. MuseScore's audio export, which starts at
the score's first measure) placed on the song clock. Also reports the alignment lag vs the stem.
usage: python -m stem2score.mixplus SONG.json RENDER.wav OUT.mp3 [--gain 0.8]"""
import argparse
import json
import subprocess
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

from .grid import load_song
from ..tools import require


def onset_env(y, sr):
    return librosa.onset.onset_strength(y=y, sr=sr, hop_length=512)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("render")
    ap.add_argument("out")
    ap.add_argument("--gain", type=float, default=0.8)
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    back, sr = sf.read(cfg["backing"], always_2d=True)
    r, sr2 = sf.read(a.render, always_2d=True)
    if sr2 != sr:
        r = librosa.resample(r.T, orig_sr=sr2, target_sr=sr).T
    start = grid.time_of(0)  # the score's first measure (pickup) on the song clock
    if start >= 0:
        r = np.vstack([np.zeros((int(round(start * sr)), r.shape[1])), r])
    else:  # the score starts before the recording: drop what lies before time 0
        r = r[int(round(-start * sr)):]
    if r.shape[1] != back.shape[1]:
        r = np.repeat(r.mean(axis=1, keepdims=True), back.shape[1], axis=1)
    n = max(len(back), len(r))
    back = np.vstack([back, np.zeros((n - len(back), back.shape[1]))])
    r = np.vstack([r, np.zeros((n - len(r), r.shape[1]))])
    # alignment check vs the stem
    stem, _ = sf.read(cfg["stem"], always_2d=True)
    e1, e2 = onset_env(stem.mean(axis=1)[:sr * 120], sr), onset_env(r.mean(axis=1)[:sr * 120], sr)
    m = min(len(e1), len(e2))
    lags = range(-20, 21)
    cc = [np.corrcoef(e1[20:m - 20], np.roll(e2, l)[20:m - 20])[0, 1] for l in lags]
    best = list(lags)[int(np.argmax(cc))]
    print(f"render vs stem: best lag {best * 512 / sr * 1000:+.0f} ms (corr {max(cc):.2f})")
    gain = a.gain * np.sqrt(np.mean(stem ** 2)) / (np.sqrt(np.mean(r ** 2)) + 1e-9)
    x = back + gain * r
    x *= 0.89 / np.abs(x).max()
    subprocess.run([str(require("ffmpeg")), "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", str(x.shape[1]), "-i", "-",
                    "-b:a", "192k", a.out], input=x.astype(np.float32).tobytes(), check=True)
    print("wrote", a.out)


if __name__ == "__main__":
    main()
