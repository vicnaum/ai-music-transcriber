"""Stage 1: run the detectors on the stem and cache their raw output in the song's work folder.

  crepe_f0.npz     CREPE (full, Viterbi) f0 + confidence, 10 ms hop       (torchcrepe)
  tsu.mid          tsumugi "default" notes (sharpest onsets)             (anime-song/tsumugi)
  tsu_other.mid    tsumugi "other_v1_5" notes
  basic_pitch.csv  basic-pitch note events (polyphonic candidates; a second-voice voter)
  cqt.npz          CQT of the stem (3 bins/semitone, 10 ms hop), for per-pitch loudness

Every file is computed once; a stage that was interrupted is simply run again (finished files are
kept). A song config may point at already computed files ("precomputed"); they are copied.
usage: amt s2s analyze SONG
"""
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np

from .. import engines
from .grid import load_config


def cqt(stem, out):
    import librosa
    y, sr = librosa.load(stem, sr=22050, mono=True)
    C = np.abs(librosa.cqt(y, sr=sr, hop_length=220, fmin=librosa.midi_to_hz(24), n_bins=72 * 3, bins_per_octave=36))
    db = 20 * np.log10(C + 1e-6)
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=220)[0]
    np.savez_compressed(out, cqt_db=db.astype(np.float16), rms_db=(20 * np.log10(rms + 1e-7)).astype(np.float16),
                        hop=220 / sr, midi0=24, bins_per_semitone=3)


def main(song):
    cfg = load_config(song)
    wd = Path(cfg["work_dir"])
    wd.mkdir(parents=True, exist_ok=True)
    pre = cfg.get("precomputed", {})
    stem = cfg["stem"]
    wav16, wav44 = wd / "stem16.wav", wd / "stem44.wav"
    # the cache belongs to one stem: if the stem changed (new separation), set the old results aside
    from ..fp import content_id
    fp = content_id(stem)
    srcf = wd / "source.json"
    old = json.loads(srcf.read_text(encoding="utf-8")).get("fp") if srcf.exists() else None
    cached = [f for f in ("stem16.wav", "stem44.wav", "crepe_f0.npz", "tsu.mid", "tsu_other.mid", "basic_pitch.csv",
                          "cqt.npz", "notes.json", "kit_track.npz") if (wd / f).exists()]
    if cached and old is not None and old != fp and not pre:  # (no record yet: adopt the cache)
        aside = wd / f"old-{time.strftime('%Y%m%d-%H%M%S')}"
        aside.mkdir()
        for f in cached:
            (wd / f).replace(aside / f)
        print(f"the part's audio changed since the last analysis: old results moved to {aside.name}/")
    srcf.write_text(json.dumps({"fp": fp, "stem": str(stem)}), encoding="utf-8")
    if not wav44.exists():
        engines.to_wav(stem, wd / "stem16.part.wav", sr=16000)
        Path(wd / "stem16.part.wav").replace(wav16)
        engines.to_wav(stem, wd / "stem44.part.wav", sr=44100)
        Path(wd / "stem44.part.wav").replace(wav44)
    lo = cfg.get("instrument", {}).get("lowest") or 58
    fmin = 110.0 if lo >= 47 else max(40.0, 440 * 2 ** ((lo - 2 - 69) / 12))  # 110 Hz = the tested setting
    jobs = {
        "crepe_f0": ("crepe_f0.npz", lambda o: engines.crepe_f0(wav16, o, fmin=fmin)),
        "tsu": ("tsu.mid", lambda o: engines.tsumugi_notes(wav44, o, "default", log=wd / "tsu.log")),
        "tsu_other": ("tsu_other.mid", lambda o: engines.tsumugi_notes(wav44, o, "other_v1_5", log=wd / "tsu_other.log")),
        "basic_pitch": ("basic_pitch.csv", lambda o: engines.basic_pitch_csv(wav44, o, log=wd / "bp.log")),
    }
    for key, (fn, job) in jobs.items():
        out = wd / fn
        if out.exists():
            print(f"{key}: cached")
            continue
        if key in pre:
            shutil.copy(pre[key], out)
            print(f"{key}: copied from {pre[key]}")
            continue
        print(f"{key}: running", flush=True)
        t0 = time.time()
        tmp = out.with_name(out.stem + ".part" + out.suffix)
        try:
            job(tmp)
        except Exception as e:  # noqa: BLE001
            if key == "basic_pitch":  # a voter only: the pipeline works without it (fewer second-voice notes)
                print(f"basic_pitch: skipped ({str(e).splitlines()[0][:200]})")
                continue
            raise
        tmp.replace(out)
        print(f"{key}: done in {time.time() - t0:.0f} s", flush=True)
    if not (wd / "cqt.npz").exists():
        print("cqt: computing", flush=True)
        cqt(str(wav44), wd / "cqt.part.npz")
        (wd / "cqt.part.npz").replace(wd / "cqt.npz")
    print("analysis cached in", wd)


if __name__ == "__main__":
    main(sys.argv[1])
