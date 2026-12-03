"""Play-along check video: MuseScore's own scrolling-score video of a MusicXML, with its audio replaced
by MuseScore's accordion + the song's backing track, aligned to the song clock.

usage: python -m stem2score.video SONG.json SCORE.musicxml OUT.mp4 [--staff-mm 9] [--title TEXT]
  - the score gets a 16:9 landscape page with big staves (readable on a tablet / TV)
  - MuseScore 4 CLI renders the video (1080p, 30 fps, 3 s lead-in) with its own playback audio
  - the backing is laid under it so that the score's first measure starts with the song
"""
import argparse
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import soundfile as sf

from .grid import load_song
from ..tools import require

LEAD_IN = 3.0  # pause before playback in the video (--ls)


def big_layout(src, dst, staff_mm, title=None):
    tree = ET.parse(src)
    root = tree.getroot()
    for d in root.findall("defaults"):
        root.remove(d)
    d = ET.Element("defaults")
    sc = ET.SubElement(d, "scaling")
    ET.SubElement(sc, "millimeters").text = f"{staff_mm:.2f}"
    ET.SubElement(sc, "tenths").text = "40"
    pl = ET.SubElement(d, "page-layout")
    w_mm, h_mm = 320.0, 180.0  # 16:9
    ET.SubElement(pl, "page-height").text = f"{h_mm / staff_mm * 40:.0f}"
    ET.SubElement(pl, "page-width").text = f"{w_mm / staff_mm * 40:.0f}"
    pm = ET.SubElement(pl, "page-margins", type="both")
    for k, v in (("left-margin", 40), ("right-margin", 40), ("top-margin", 30), ("bottom-margin", 30)):
        ET.SubElement(pm, k).text = str(v)
    idx = [i for i, el in enumerate(list(root)) if el.tag == "part-list"][0]
    root.insert(idx, d)
    if title:
        for w in root.iter("work-title"):
            w.text = title
        for c in root.iter("credit-words"):
            if c.text and "accordion" in c.text:
                c.text = title
    tree.write(dst, encoding="UTF-8", xml_declaration=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("score")
    ap.add_argument("out")
    ap.add_argument("--staff-mm", type=float, default=9.0)
    ap.add_argument("--title", default=None)
    ap.add_argument("--acc-gain", type=float, default=0.9, help="accordion level relative to the original stem's")
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(out.parent)) as td:
        td = Path(td)
        xml = td / "score_video.musicxml"
        big_layout(a.score, xml, a.staff_mm, a.title)
        raw_mp4 = td / "musescore.mp4"
        from ..engines import mscore
        mscore(["-o", str(raw_mp4), "--score-video", "--resolution", "1080p", "--fps", "30", "--ls", str(LEAD_IN), str(xml)],
               timeout=3600)
        acc_wav = td / "acc.wav"
        subprocess.run([str(require("ffmpeg")), "-v", "error", "-y", "-i", str(raw_mp4), "-vn", "-ac", "2", "-ar", "44100", str(acc_wav)], check=True)
        acc, sr = sf.read(acc_wav, always_2d=True)
        back, sr2 = sf.read(cfg["backing"], always_2d=True)
        stem, _ = sf.read(cfg["stem"], always_2d=True)
        assert sr == sr2 == 44100
        shift = LEAD_IN - grid.time_of(0)  # video time of song time 0
        back = np.vstack([np.zeros((int(round(shift * sr)), back.shape[1])), back])
        n = max(len(acc), len(back))
        acc = np.vstack([acc, np.zeros((n - len(acc), 2))])
        back = np.vstack([back, np.zeros((n - len(back), back.shape[1]))])
        g = a.acc_gain * np.sqrt(np.mean(stem ** 2)) / (np.sqrt(np.mean(acc[acc.any(axis=1)] ** 2)) + 1e-9)
        x = back + g * acc
        x *= 0.89 / np.abs(x).max()
        mix = td / "mix.wav"
        sf.write(mix, x.astype(np.float32), sr)
        subprocess.run([str(require("ffmpeg")), "-v", "error", "-y", "-i", str(raw_mp4), "-i", str(mix), "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(out)], check=True)
    print("wrote", out)


if __name__ == "__main__":
    main()
