# Third-party software

Nothing below is included in this repository. `amt setup` downloads it from the original sources
(pinned versions), or the Python package manager installs it from PyPI / download.pytorch.org.

| What | Licence | Used for | Source |
|---|---|---|---|
| tsumugi (code, pinned commit) | MIT | note transcription, chords/key, a second opinion on tempo/meter | github.com/anime-song/tsumugi |
| tsumugi weights (best_model, other_v1_5, beat_chord_key) | MIT | the same | huggingface.co/anime-song/instrument_agnostic_amt |
| tempo-map (code, pinned commit, GitHub source archive) | by this plugin's author (vicnaum); no licence file in the repository yet | beats, downbeats and meter of the beat grid | github.com/vicnaum/tempo-map |
| Beat This 1.1.0 (code) and its small0 weights | MIT (code and published weights) | the beat/downbeat model tempo-map runs | PyPI (beat-this); weights from cloud.cp.jku.at (CPJKU) |
| rotary-embedding-torch, soxr | MIT / LGPL-2.1 | Beat This dependencies | PyPI |
| torchcrepe + CREPE "full" model | MIT | pitch tracking | PyPI |
| basic-pitch 0.4.0 (own environment) | Apache-2.0 | second-voice voter | PyPI |
| PyTorch, torchaudio | BSD-3 | model inference | PyPI / download.pytorch.org |
| librosa, numpy, scipy, soundfile, music21, pretty_midi, mido, pillow, fonttools, einops, dlchordx, truststore, certifi, requests | ISC/BSD/MIT/LGPL/Apache/MPL (see each) | analysis, notation, rendering | PyPI |
| Matplotlib | Matplotlib License (PSF-based; see matplotlib.org/stable/project/license.html) | spectrogram images for the transcriber | PyPI |
| FFmpeg 9.1 "essentials" (gyan.dev build) | GPL-3.0 | audio/video conversion, H.264 | gyan.dev |
| LilyPond 2.26.0 | GPL-3.0 | engraving, the AI transcriber's score format | lilypond.org (GitLab releases) |
| FluidSynth 2.6.3 | LGPL-2.1 | MIDI rendering | github.com/FluidSynth/fluidsynth |
| MuseScore 4 (installed by winget if missing) | GPL-3.0; MS Basic soundfont MIT | score files, playback, video engraving | musescore.org |
| Verovio toolkit (wasm) | LGPL-3.0 | optional bar-by-bar review page | verovio.org |
| MVSep (web API, the user's own account) | service terms of mvsep.com | separation | mvsep.com |

The play-along video generator and the stem2score tools in `tool/src/amt/` are original code of this
project (MIT).
