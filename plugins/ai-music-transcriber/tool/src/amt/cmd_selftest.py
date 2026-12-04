"""amt selftest: run every program once on a 10-second synthetic song and time it.

The fixture is generated here (no recordings are shipped): an accordion-like melody (reed harmonics
with tremolo) over a backing of bass, chords and a click, 100 bpm, 4/4, in A minor.
"""
import shutil
import tempfile
import time
import traceback
from pathlib import Path

import numpy as np

from . import engines, tools

SR = 44100
BPM = 100.0
MELODY = [(0, 69, 1), (1, 72, 1), (2, 76, 2), (4, 74, 1), (5, 72, 0.5), (5.5, 71, 0.5), (6, 69, 2),
          (8, 71, 1), (9, 72, 1), (10, 74, 2), (12, 76, 1), (13, 74, 1), (14, 72, 2)]  # beat, midi, beats
CHORDS = [(0, [57, 60, 64]), (4, [62, 65, 69]), (8, [52, 56, 59]), (12, [57, 60, 64])]  # Am Dm E Am


def tone(midi, dur, sr=SR, harmonics=(1, .6, .45, .3, .2, .12), trem=6.0, amp=0.25):
    t = np.arange(int(dur * sr)) / sr
    f = 440 * 2 ** ((midi - 69) / 12)
    y = sum(a * np.sin(2 * np.pi * f * (k + 1) * t * (1 + 0.0007 * k)) for k, a in enumerate(harmonics))
    env = np.minimum(1, t / 0.02) * np.minimum(1, (dur - t) / 0.05).clip(0)
    return amp * y * env * (1 + 0.15 * np.sin(2 * np.pi * trem * t))


def make_fixture(d: Path, lead=0.5):
    beat = 60 / BPM
    n = int((lead + 16 * beat + 1) * SR)
    stem, back = np.zeros(n), np.zeros(n)
    for b, m, L in MELODY:
        y = tone(m, L * beat * 0.95)
        i = int((lead + b * beat) * SR)
        stem[i:i + len(y)] += y
    for b, notes in CHORDS:
        for k in range(4):
            i = int((lead + (b + k) * beat) * SR)
            bass = tone(notes[0] - 12, beat * 0.9, harmonics=(1, .3), trem=0, amp=0.3)
            back[i:i + len(bass)] += bass
            for m in notes:
                y = tone(m, beat * 0.5, harmonics=(1, .4, .2), trem=0, amp=0.08)
                back[i:i + len(y)] += y
            click = np.exp(-np.arange(int(0.03 * SR)) / (0.004 * SR)) * np.random.default_rng(k).normal(0, .3 if k == 0 else .15, int(0.03 * SR))
            back[i:i + len(click)] += click
    import soundfile as sf
    sf.write(d / "stem.wav", stem / max(1, np.abs(stem).max() * 1.1), SR)
    sf.write(d / "backing.wav", back / max(1, np.abs(back).max() * 1.1), SR)
    sf.write(d / "mix.wav", (stem + back) / max(1, np.abs(stem + back).max() * 1.1), SR)
    return lead


LY = r"""\version "2.24.0"
\header { tagline = ##f }
\score { \fixed c' { \key a \minor \time 4/4 \tempo 4 = 100
  a4 c' e'2 | d'4 c'8 b a2 | b4 c' d'2 | e'4 d' c'2 \bar "|." }
  \layout { } \midi { } }
"""


def add_args(p, name):
    p.add_argument("--keep", help="keep the work folder here instead of a temp folder")
    p.add_argument("--skip", default="", help="comma list of steps to skip")


def run(args):
    d = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="amt-selftest-"))
    d.mkdir(parents=True, exist_ok=True)
    print(f"selftest folder: {d}")
    skip = set(filter(None, args.skip.split(",")))
    results = []

    def step(name, fn):
        if name in skip:
            return
        t0 = time.time()
        try:
            info = fn() or ""
            results.append((name, True, time.time() - t0, info))
            print(f"  ok    {name:12s} {time.time() - t0:6.1f} s  {info}", flush=True)
        except Exception as e:  # noqa: BLE001
            results.append((name, False, time.time() - t0, str(e)))
            print(f"  FAIL  {name:12s} {time.time() - t0:6.1f} s  {e}", flush=True)
            traceback.print_exc()

    step("fixture", lambda: (make_fixture(d), "10 s stem + backing")[1])
    step("ffmpeg", lambda: (engines.to_wav(d / "stem.wav", d / "stem16.wav", sr=16000), "")[1])

    def crepe():
        engines.crepe_f0(d / "stem16.wav", d / "crepe.npz", progress=False)
        z = np.load(d / "crepe.npz")
        f0 = z["crepe_f0"][z["crepe_conf"] > 0.5]
        midi = np.round(12 * np.log2(f0[np.isfinite(f0)] / 440) + 69)
        return f"voiced {np.mean(z['crepe_conf'] > 0.5):.0%}, pitches {sorted(int(x) for x in set(midi.astype(int)))}"
    step("crepe", crepe)

    def tsu():
        engines.tsumugi_notes(d / "stem.wav", d / "stem_tsu.mid", log=d / "tsu.log")
        import pretty_midi
        notes = [n for i in pretty_midi.PrettyMIDI(str(d / "stem_tsu.mid")).instruments for n in i.notes]
        return f"{len(notes)} notes (expected {len(MELODY)}): {[n.pitch for n in sorted(notes, key=lambda n: n.start)]}"
    step("tsumugi", tsu)

    def beats():
        engines.tsumugi_notes(d / "backing.wav", d / "backing_tsu.mid", log=d / "tsu_b.log")
        engines.tsumugi_beats(d / "backing_tsu.mid", d / "beats.json", log=d / "beats.log")
        import json
        j = json.loads((d / "beats.json").read_text(encoding="utf-8"))
        bt = np.array(j["beats"])
        bpm = 60 / np.median(np.diff(bt)) if len(bt) > 2 else 0
        chords = [c["chord"] for c in j.get("chords", [])]
        meters = sorted({m.get("meter") for m in j.get("meters") or []})
        return f"bpm {bpm:.1f} (expected {BPM:.0f}), meter {'/'.join(meters) or '?'} (expected 4/4), chords {chords}"
    step("beats", beats)

    def tempomap():
        import json
        from .workflow import TEMPO_MAP_DECODER, TEMPO_MAP_MODE
        engines.tempo_map(d / "backing.wav", d / "tempo_map.json", decoder=TEMPO_MAP_DECODER, mode=TEMPO_MAP_MODE,
                          log=d / "tempo_map.log")
        j = json.loads((d / "tempo_map.json").read_text(encoding="utf-8"))
        bt = np.array([b["time"] for b in j["beats"]])
        bpm = 60 / np.median(np.diff(bt)) if len(bt) > 2 else 0
        meters = sorted({m["beats_per_bar"] for m in j.get("meter_changes") or []})
        return f"bpm {bpm:.1f} (expected {BPM:.0f}), meter {meters or '?'} (expected [4]), {len(bt)} beats"
    step("tempo-map", tempomap)

    def lily():
        (d / "t.ly").write_text(LY, encoding="utf-8")
        engines.lilypond(d / "t.ly", d, formats=("pdf",))
        return f"pdf {(d / 't.pdf').exists()}, midi {(d / 't.midi').exists() or (d / 't.mid').exists()}"
    step("lilypond", lily)

    def m21_and_back():
        import music21 as m21
        s = m21.converter.parse("tinyNotation: 4/4 a4 c' e'2 d'4 c'8 b a2")
        s.write("musicxml", fp=str(d / "t.musicxml"))
        engines.musicxml2ly(d / "t.musicxml", d / "t_conv.ly")
        return f"musicxml2ly -> {(d / 't_conv.ly').stat().st_size} bytes"
    step("musicxml2ly", m21_and_back)

    def fluid():
        mid = d / "t.midi" if (d / "t.midi").exists() else d / "t.mid"
        engines.fluidsynth_render(mid, d / "t_render.wav")
        import soundfile as sf
        y, sr = sf.read(d / "t_render.wav")
        return f"{len(y) / sr:.1f} s, peak {np.abs(y).max():.2f}"
    step("fluidsynth", fluid)

    def ms():
        engines.mscore(["-o", d / "t_ms.pdf", d / "t.musicxml"], timeout=300)
        engines.mscore(["-o", d / "t_ms.ogg", d / "t.musicxml"], timeout=300)  # playback audio (the plus track)
        return f"pdf {(d / 't_ms.pdf').exists()}, audio {(d / 't_ms.ogg').stat().st_size >> 10} KB"
    step("musescore", ms)

    def video():
        ff = tools.require("ffmpeg")
        engines.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:s=1920x1080:r=30:d=2",
                     "-i", d / "mix.wav", "-t", "2", "-c:v", "libx264", "-profile:v", "high", "-level:v", "4.0",
                     "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", "-shortest", d / "t.mp4"])
        return f"mp4 {(d / 't.mp4').stat().st_size >> 10} KB"
    step("video", video)

    bad = [r for r in results if not r[1]]
    print("SELFTEST", "OK" if not bad else f"FAILED: {', '.join(r[0] for r in bad)}")
    if not args.keep and not bad:
        shutil.rmtree(d, ignore_errors=True)
    return 1 if bad else 0
