# Workflow details and troubleshooting

AMT = `uv run --no-project --python 3.12 "${CLAUDE_PLUGIN_ROOT}/tool/amt.py"`.
Song folder layout: see `AMT -h` and the top of `tool/src/amt/workflow.py`. Default songs folder:
`~/Music/AI-transcriber/<title>` (Windows: `C:\Users\<name>\Music\AI-transcriber\<title>`).
Data folder (programs, models, the MVSep token, settings): `%LOCALAPPDATA%\ai-music-transcriber`
(macOS/Linux: `~/.local/share/ai-music-transcriber`). `AMT doctor` prints both.

## 0. new
`AMT new FILE --title T [--artist A] [--instrument accordion|bayan|piano|guitar|violin|flute|saxophone|
trumpet|clarinet|voice|organ] [--dir FOLDER]` copies the recording to `input/original.*` and writes
`song.json`. The instrument sets the General MIDI sound (accordion = 21) and the MVSep model.
`--chord-spelling standard|german|german_pure` (default standard; german = H and B♭, german_pure = H and B,
Es, Fis). Running `new` again for the same recording with another `--chord-spelling` changes it (then
`AMT import SONG` again).
Any format ffmpeg reads works (WAV, FLAC, MP3, AAC/M4A, ...).

## 1. separate
- `AMT separate SONG` — MVSep server model, two passes (pass 2 runs the model again on what pass 1 left
  in the backing and adds the remainder back to the part). Output `stems/part.flac`, `stems/backing.flac`
  (+ mp3). Jobs are remembered in `stems/mvsep/`; re-running resumes. Free accounts allow one job at a
  time and about 50 a day, and at most 10 minutes and 100 MB per file (checked before each upload:
  MVSEP_LIMIT); each job takes ~2–5 minutes plus the queue. Only the audio is uploaded (no cover art, no
  tags).
- `--passes 1` for a quick single pass.
- **The user already has the minus** (the same recording without their part, sample-aligned, e.g. the studio
  backing the plus was made from): `AMT separate SONG --minus "<minus file>"` subtracts it (part = plus −
  minus after aligning time and level). The tool reports how well they cancel; if they do not (a
  different recording or edit), it says so: use MVSep instead.
- **Already separated elsewhere:** `AMT separate SONG --part "<part file>" --backing "<backing file>"`
  (any format; converted to `stems/part.flac` and `stems/backing.flac`).
- **Without MVSep (no token, no internet):** there is no local model of comparable quality. Options: the user
  uses mvsep.com in the browser themselves (model "MVSep Accordion", download both files) and you run
  `--part/--backing`; or the minus route above.

## 2. grid
`AMT grid SONG` finds the beats, downbeats and meter in the backing audio with tempo-map (the Beat This
model, structured decoder; about 10–20 s for a 4-minute song on a CPU). It also transcribes the backing
with tsumugi and runs tsumugi's beat/meter/chord/key model on that (chords and key come from it, a few
minutes on a CPU, cached for `chords`). If the two disagree on the tempo (more than 4 %) or the meter, the
report says "WARNING: the two beat detectors disagree": ask the user to check the click track very
carefully. Beats missing inside a break or stop are filled in evenly, so the bars keep counting. If
tempo-map cannot run (not installed yet: `AMT setup`), the grid uses tsumugi's beats and says so.
It writes `song.json → grid`:
- steady tempo: `{"bpm", "bar1" (s), "meter", "pickup_beats", "bars"}`
- moving tempo: `{"beats_file": "grid/beats.txt", "meter", "pickup_beats", "bars"}` (one beat time per line)
It also sets `key` (music21 name: lower case = minor, `b-` = B♭ minor) and writes `grid/report.txt` and
`grid/click_check.mp3` (the recording with clicks: high = beat 1).
Fixes after their ear check:
- clicks early/late by a constant amount: `--bar1 <seconds>` (the time of bar 1's first beat)
- twice too fast or slow: `--bpm <half or double>`
- the bar starts on the wrong beat: move `--bar1` by whole beats (60/bpm seconds)
- the part starts before bar 1 (an upbeat): `--pickup <beats>`
- the backing starts with a count-in: the grid counts the count-in bars as bars 1, 2…; to start at the
  music, `--bar1 <seconds of the first real downbeat>`
- a manual grid needs `--bpm` and `--bar1` together (`--bars` if the automatic count, up to the last
  clear attack, is wrong).
A re-run or correction keeps the meter, pickup and bar count of the previous grid (the bar count only if
the tempo and meter stay; the report says "kept from the previous grid"); give `--meter` / `--pickup` /
`--bars` again only to change them, or `--redetect` to detect everything afresh (e.g. after a new
separation).
To find bar 1 by ear yourself: `AMT tool view SONG 1 2` shows onsets and loudness per 16th (it works right
after the grid; the pitch line appears only after `draft`).
The meter: 2/4–6/4 work everywhere (score, MuseScore, videos). The beat model sometimes counts a waltz in
two-bar groups (6/4); the grid step checks the bass accents and turns that into 3/4. If the high click
falls on every other bar line, re-run with `--meter 3` (or `--meter 4`/`--meter 2`).
Overrides: `--bpm` alone keeps the detected phase; `--bar1` alone keeps the detected tempo; both = fully
manual grid.

## 3. chords
`AMT chords SONG` → `chords/bars.json` (per bar, half-bar resolution, English names; the MuseScore files
and videos show them in the song's `chord_spelling`: `german` = H for B natural, as Russian/German/Central-European
musicians read them, or `standard`).

## 4. draft
`AMT draft SONG` = analyze (CREPE pitch at 10 ms, tsumugi notes ×2, basic-pitch, CQT; cached in `work/`)
→ extract (melody, graces, second voice, velocities → `work/notes.json`) → score (`draft/auto/score.*`).
It sets the melody range in `song.json → instrument.lowest/highest` from the part (notes below
`lowest` count as the left hand / accompaniment and are dropped); set them by hand and re-run if the
melody really goes lower. CPU times (4-minute song): CREPE ~15–20 min, tsumugi ~2 min, basic-pitch ~1 min.

## 5. refs
`AMT refs SONG FILE...` copies reference scores to `refs/`, converts MusicXML to LilyPond
(`musicxml2ly`) and writes `refs/refs_dump.txt`. See references.md for finding good ones.

## 6. kit
`AMT kit SONG [--trusted refs/FILE]` → `ai/BRIEF.md` (the transcriber's brief, from
`references/transcriber_brief.md`), `ai/inputs/*`, `ai/skeleton.ly`. Re-run it after new references or a
grid change. If you know the form (intro/verses/choruses), put it in `song.json → sections`
(`{"1": "Intro", "5": "Chorus 1"}`) before `kit`; otherwise the transcriber writes `ai/sections.json` (if it exists, the videos use it rather than
song.json's sections).

## 7. the transcriber agent
One agent, whole song, model opus, max effort (the plugin's `transcriber` agent has that set). First
round without any of the player's comments. Corrections later go to the same agent (SendMessage). The
deliverables: `ai/transcription.ly`, `ai/NOTES.md`, `ai/sections.json`. If the agent's session is lost, start a
new transcriber with: "Read SONG/ai/BRIEF.md (AMT = the tool prefix); your previous version is ai/transcription.ly with ai/NOTES.md; the player's
corrections: …; revise it."

## 8. import / plus / video
- `AMT import SONG [file.ly]` → `score/score.txt` (our editable text format), `score/score.musicxml` (with
  chords), `score/score_with_feel.musicxml` (+ `.mscz`: hidden tempo marks so MuseScore plays with the
  recording's timing; hide the grey marks in MuseScore with View → Show → Show invisible), `score/*.pdf`.
  If the LilyPond file uses a different pickup than the grid, fix the grid (`AMT grid … --pickup`) first.
  Everything is built in `score.staging/` and replaces `score/` only when the whole import worked, as one
  revision (`score/revision.json`); an interrupted import leaves the previous score as it was.
- `AMT plus SONG [--gain 0.8]` → `video/plus.mp3`: MuseScore renders the feel score, placed on the song's
  clock and mixed with the backing. `video/plus.json` records what it was made from (score revision, the
  exact file MuseScore played, stem, backing, grid, gain); `video` refuses an outdated plus track
  (PLUS_STALE).
- `AMT video SONG [--draft A-B] [--only minus|plus]` → `video/<title>_<instrument>_minus.mp4`, `_plus.mp4`,
  `<title>_<instrument>.pdf`. 1920×1080 H.264 High@L4.0 + AAC 44.1 kHz (plays on Samsung tablets; Level 5
  does not). An upbeat (pickup) with notes becomes a full first bar in the video (VIDEO_BAR_OFFSET 1: video
  bar numbers = score bar numbers + 1); an empty pickup is dropped.
- `AMT open SONG [--which score_with_feel]` opens the score in MuseScore. MuseScore has no audio track for
  the backing (the user hears the backing in the plus video).

## Video time → bar
The video shows bar numbers. If the user gives a time in the video: `AMT video-bar SONG 1:23` (add
`--video FILE.mp4` for a video other than the newest one) prints the video bar, the beat and the score
bar. It reads that video's own timing (`<video>.timing.json`, written beside each finished render: the audio is delayed for the count-in when
the song starts early or with a pickup, and a pickup with notes shifts the video's bar numbers by one), so
do not compute it from the grid by hand. `AMT tool bars SONG A B` prints what was detected in those bars.

## Advanced
- `AMT tool …` — the transcriber's tools (see `AMT tool -h`); `AMT s2s STAGE …` — single stem2score
  stages; `AMT playalong check|render SONG/video/song` — the video generator directly; `AMT py script.py`
  — a Python script in the tool's environment.
- Settings: `<data>/settings.json`: `"songs_dir"`, `"programs": {"mscore": "...", "ffmpeg": "...", ...}`
  to use other installations, `"torch": "cpu" | "cu128"` (or `AMT setup --torch cpu`).

## Troubleshooting
- **MUSESCORE_OPEN**: MuseScore's command line hangs while MuseScore is open. Ask the user to save and close
  MuseScore, then re-run the command.
- **NO_TOKEN**: the MVSep token is missing (step 1: `AMT mvsep-token --ask`).
- **NO_WINDOW**: the token window could not open (no desktop session) or was cancelled.
- **"… is not installed: run `amt setup`"**: run `AMT setup`.
- **METER**: the video supports 2/4 to 6/4.
- **LY_VOICES / LY_RHYTHM**: the score has three different note lengths sounding at once, or a rhythm finer
  than 32nds / 16th triplets (quintuplets, 32nd triplets, 64ths): ask the transcriber to rewrite those bars.
- **PICKUP**: the transcriber wrote a pickup that is not whole beats; ask the agent to write it as whole
  beats (rests first).
- **UNSAFE_LY**: the LilyPond file contains Scheme code that could run programs, touch files or load other
  files (`system`, `open-file`, `load`, `getenv`, `ly:gulp-file`, `use-modules`, ... or an `\include`), so
  it was not compiled (`tool check`, `tool render` and `import` all use this check). Ask the transcriber to
  remove that code; ordinary notation, overrides and markup are fine. This is a guard, not a sandbox.
- **PLUS_STALE**: the plus track is older than the score/backing/grid: `AMT plus SONG`, then `AMT video SONG`.
- **GRID_CHANGED**: the grid was changed after the score was imported (each import records the grid it was
  built for): `AMT import SONG`, then `plus` and `video`.
- **SCORE_IN_USE / STEMS_IN_USE**: a file is open in another program (MuseScore, a player, a PDF viewer);
  nothing was replaced. Close it and run the command again.
- **MVSEP_LIMIT**: the file is over the free plan's 10 minutes / 100 MB: a premium MVSep account, the user's
  own stems or minus (step 1), or a shorter recording.
- **NO_MELODY**: no detector found a melody in the part (silent, rhythm-only or a poor separation): listen
  to `stems/part.mp3`, then separate again or use better stems.
- **LilyPond warnings** (printed by `import` and `tool check`): bar-check failures mean a bar has the wrong
  length; send them to the transcriber.
- **EXISTS**: another song already uses that folder name: give a different --title or --dir.
- **CHECKSUM**: a downloaded program/model is not the expected file (model files are checked again before
  every use); run `AMT setup` again (the bad file is set aside and downloaded afresh); if it repeats,
  report it to the plugin author.
- **The grid is off** (notes in the draft look shifted by a 16th everywhere, or bar numbers drift): fix
  the grid (step 2) and re-run grid → chords → draft (the detector cache in work/ is kept).
- **CUDA warning in `AMT doctor`**: the NVIDIA driver is too old for the GPU build. Either update the
  driver or `AMT setup --torch cpu`.
- **A step was interrupted**: run it again; finished parts are reused.
- **SSL/certificate errors while downloading**: the tool uses the Windows certificate store; check the
  internet connection or a proxy/antivirus that intercepts HTTPS.
