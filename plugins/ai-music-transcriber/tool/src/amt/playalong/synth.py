"""The "plus" audio when the song folder has none: the written part synthesized on the song's timing
(port of scripts/synth_part.py: MIDI -> fluidsynth with a General MIDI soundfont, GM Accordion) and
mixed over the minus with fixed gains, one gain bringing the peak to -1 dBFS (scripts/mix_plus.py;
no loudnorm, it flattens dynamics).
"""
import re
import subprocess
from pathlib import Path

from . import config

SYNTH_VERSION = "1"  # bump when the synthesis or mix changes: cached plus tracks are keyed on it
GRACE = 0.07  # s before the main note


def part_midi(events, timing, out_mid, program=21, velocity=96):
    """Note events (score.events) -> MIDI with every note at its time on the timing: along the
    per-beat times where timing.json has them (a floating tempo), else evenly through each bar."""
    import pretty_midi
    ev = [e for e in events if e["midi"]]
    pm = pretty_midi.PrettyMIDI(initial_tempo=120)
    inst = pretty_midi.Instrument(program=program)
    open_notes = {}  # pitch -> start time, for ties

    def at(bar, beat):  # beats past the bar end belong to the next bar(s)
        while beat >= timing.meter and bar < timing.n:
            bar, beat = bar + 1, beat - timing.meter
        return timing.time_at(bar, beat)
    for i, e in enumerate(ev):
        t0 = at(e["bar"], e["beat"])
        if e.get("grace"):
            for p in e["midi"]:
                inst.notes.append(pretty_midi.Note(velocity - 10, p, max(t0 - GRACE, 0.0), t0))
            continue
        t1 = at(e["bar"], e["beat"] + e["dur"])
        nxt = next((x for x in ev[i + 1:] if not x.get("grace")), None)
        for p in e["midi"]:
            start = open_notes.pop(p, t0)
            if e["tie"] and nxt and p in nxt["midi"]:
                open_notes[p] = start  # continues into the next event
            else:
                inst.notes.append(pretty_midi.Note(velocity, p, start, max(t1 - 0.01, start + 0.02)))
    pm.instruments.append(inst)
    pm.write(str(out_mid))
    return len(inst.notes)


def render_part(events, timing, out_wav, cfg):
    out_wav = Path(out_wav)
    mid = out_wav.with_suffix(".mid")
    n = part_midi(events, timing, mid, int(cfg["program"]), int(cfg["velocity"]))
    subprocess.run([config.fluidsynth(), "-ni", "-q", "-g", str(cfg["fluidsynth_gain"]), "-r", "44100",
                    "-F", str(out_wav), config.soundfont(), str(mid)], check=True,
                   capture_output=True)
    return n


def mix_plus(minus, part, out, part_db=10.0):
    """minus + part (part_db relative to its rendered level), then one fixed gain to peak -1 dBFS
    (peak read with astats in float: volumedetect works in s16 and clips the reading at 0 dB)."""
    graph = (f"[0:a]aresample=44100[m];[1:a]aresample=44100,apad,volume={part_db}dB[p];"
             f"[m][p]amix=inputs=2:duration=first:normalize=0")

    def run(extra, outargs):
        return subprocess.run([config.ffmpeg(), "-v", "info", "-y", "-i", str(minus), "-i", str(part),
                               "-filter_complex", graph + extra, *outargs], capture_output=True, text=True).stderr
    log = run(",astats=measure_perchannel=none:measure_overall=Peak_level", ["-f", "null", "-"])
    peaks = re.findall(r"Peak level dB: (-?[\d.]+|-inf)", log)
    if not peaks:
        raise SystemExit(f"mix: could not read the peak level:\n{log[-1500:]}")
    peak = float(peaks[-1])
    gain = -1.0 - peak
    run(f",volume={gain:.2f}dB", ["-c:a", "pcm_s16le", str(out)])
    return peak, gain
