---
name: music-transcriber
description: >-
  Turns a recording that contains a player's part (a "plus" / «плюс», «плюсовка») into sheet music
  and play-along videos: separates the part from the backing (MVSep, two passes), finds the beat grid,
  transcribes a score with an AI transcriber (LilyPond -> MusicXML / MuseScore), and renders minus and
  plus videos for a tablet. Works for solo instruments such as accordion. Use when the user
  wants notes / a score / a transcription of a part in a recording, a minus or plus track or video, a
  play-along, «ноты», «расписать партию», «снять ноты», «минусовка», «плюсовка», «видео для
  планшета», or names this plugin; also to continue or fix a song started earlier.
---

# Music transcriber: recording -> score -> play-along videos

## Who you are talking to
The user is usually a musician who plays the part (accordion, piano, guitar, violin, sax, ...),
often **not technical**.
- **Talk in the user's own language** (whatever language they write in), short and plain, as a helpful
  colleague. No programming terms, no commands, no file paths unless the user asks (say "the song
  folder", "the score file"). Musical terms are fine. The quoted messages below are examples in
  Russian: say the same thing in the user's language.
- The user wants it automated: you run every step yourself; the user only listens, watches and tells you what is
  wrong in their own words. Ask the user only at the checkpoints below.
- Before every long step say how long it will take and that the user can wait or do something else.

## How to run the tools
Everything is one command line tool, `amt`. Run it exactly like this (call this prefix AMT below):

    uv run --no-project --python 3.12 "${CLAUDE_PLUGIN_ROOT}/tool/amt.py" <command> ...

- Quote every path with double quotes; forward slashes work everywhere. Song folders and file names
  may contain Cyrillic letters and spaces: that is fine.
- **Long steps** (setup, separate, grid, draft, plus, video): start them with your shell tool's
  background option (run_in_background) and wait for the completion notice; they print progress. If a
  step is interrupted, run the same command again: finished parts are kept.
- `AMT status "<song>"` shows which steps are done and what is next. `AMT <command> -h` shows options.
- A song can be named by its folder path, its folder name, or its title.

## First time on this computer
1. `uv --version`. If uv is missing: `winget install --id astral-sh.uv -e --accept-source-agreements
   --accept-package-agreements` (Windows), or `powershell -ExecutionPolicy ByPass -c "irm
   https://astral.sh/uv/install.ps1 | iex"`. A fresh install is not on PATH until Claude Code restarts:
   use the full path meanwhile — Git Bash: `"$LOCALAPPDATA/Microsoft/WinGet/Links/uv.exe"` or
   `~/.local/bin/uv.exe`; PowerShell: `& "$env:LOCALAPPDATA\Microsoft\WinGet\Links\uv.exe" ...` or
   `& "$HOME\.local\bin\uv.exe" ...` (find it with `where.exe uv`). If even that fails, ask the user to
   restart Claude Code (`/exit`, then `claude --continue`).
2. `AMT setup` (background; downloads about 2 GB the first time: Python packages, ffmpeg, LilyPond,
   FluidSynth, the tsumugi models; installs MuseScore 4 with winget if missing). It ends with ALL OK or
   a list of what is missing. It picks the NVIDIA GPU build automatically when the computer has one.
3. `AMT selftest` (a 10-second synthetic song through every program; prints the timings). Tell the user in
   one sentence that everything is installed.

## The workflow (one song)
Read `references/workflow.md` for the details of every step (options, what the output means, what to
do when something looks wrong). In short:

0. **Start.** The user gives you the recording (a path, or a file the user dropped in). Ask for the song's title if
   unclear, and which instrument is the part (if they don't say, ask). Chord spelling: German
   (H = B natural, B = B-flat; the norm for Russian, German, Scandinavian and Central-European
   musicians) or standard (B = B natural); infer it from the user's language and ask if unsure. Run
   `AMT new "<file>" --title "<title>" [--artist "<artist>"] --instrument <instrument> --chord-spelling german|standard`.
   If it prints a NOTE about a low-quality file, ask once whether the user has a better copy (WAV/FLAC).
1. **Separate** the part from the backing with MVSep (their own free mvsep.com account).
   - `AMT mvsep-token` checks the saved token. If it prints NO_TOKEN, ask the user to get their key:
     «Нужен ваш ключ MVSep. Откройте сайт mvsep.com, войдите в свой аккаунт и откройте страницу
     https://mvsep.com/ru/full_api — там написан ваш API-ключ (длинная строка). Скопируйте его.
     Сейчас откроется маленькое окно — вставьте ключ туда и нажмите «Сохранить».» Then run
     `AMT mvsep-token --ask` (a small window; the key goes straight to a file on this computer and never
     into this chat). Never ask the user to paste the key into the chat. If the window cannot open (NO_WINDOW),
     ask the user to open PowerShell themselves (Start → «PowerShell»), and give the user exactly this line to paste
     there and run: `AMT mvsep-token --prompt` (write it out with the real path), then to paste the key
     at the prompt and press Enter (nothing is shown while pasting). If the user pastes the key into the chat
     anyway, save it with `AMT mvsep-token "<key>"` once, and do not repeat it.
   - MVSep receives the recording (and, in pass 2, the backing with the remainder). Tell the user once that the
     song is uploaded to mvsep.com for the separation.
   - `AMT separate "<song>"` (background; two jobs on MVSep's server: 10–40 minutes, mostly waiting
     in MVSep's queue).
   - Offer: «Можете послушать: stems/part.mp3 — только аккордеон, stems/backing.mp3 — минус.»
     Not required.
   - No token and the user does not want one: see workflow.md ("Without MVSep").
2. **Beat grid.** `AMT grid "<song>"` (background, a few minutes). Read its report:
   - **meter**: 2/4, 3/4 (waltz), 4/4, 5/4, 6/4 all work. If a waltz came out as 6/4 or the bars sound
     twice too long/short, fix it with `--meter` (see workflow.md).
   - "the tempo moves": the grid follows the measured beats; ask the user to check the click track carefully.
   - **Checkpoint 1 (by ear):** send the user `grid/click_check.mp3`: «Послушайте начало и пару мест в
     середине: щелчки должны идти точно в долю, высокий щелчок — на первую долю каждого такта. Всё
     совпадает?» If not, ask what is off (late/early, twice too fast/slow, the bar starts elsewhere)
     and re-run with `--bar1 S --bpm X --meter N --pickup K` (see workflow.md).
3. **Chords** from the backing: `AMT chords "<song>"`.
4. **Automatic draft:** `AMT draft "<song>"` (background; the longest step on a computer without a
   graphics card: about 4–6 times the song's length; minutes with an NVIDIA GPU).
5. **References** (optional, strongly improves the result): 3–6 published arrangements of the tune.
   See `references/references.md` (musescore.com: only highly rated scores, most uploads are poor; the user
   picks the best by ear; download MusicXML; PDFs are fine too). `AMT refs "<song>" "<file>" ...`.
6. **Kit:** `AMT kit "<song>" [--trusted "refs/<file>"]` prepares `ai/BRIEF.md` and all inputs.
7. **AI transcription** (the step that makes the score good). Launch ONE agent for the whole song:
   the plugin's `transcriber` agent (Agent tool, subagent_type `ai-music-transcriber:transcriber`; if
   that type is not available, a general-purpose agent with model `opus` and effort `max`), prompt:
   `Read <song folder>/ai/BRIEF.md and do the task it describes.` It runs about 30–90 minutes; tell
   the user. Never split the song between agents, never add your own per-bar hints to the first round.
   **Remember the agent's id**: every later correction goes to the same agent (SendMessage), which
   keeps its context.
8. **Import, plus track, videos:**
   `AMT import "<song>"` (score/: MusicXML + MuseScore files, a "feel" version that plays with the
   recording's timing, PDFs), then `AMT plus "<song>"` (MuseScore's playback of the score over the
   backing), then `AMT video "<song>"` (background; minus and plus videos 1920×1080 for the tablet +
   the printable PDF, in video/). For a quick look first: `AMT video "<song>" --draft 1-16`.
   MuseScore must be closed while these run (the tool says MUSESCORE_OPEN otherwise: ask the user to close it).
   If `video` prints VIDEO_BAR_OFFSET 1 (the song starts with an upbeat that has notes), the video's bar
   numbers are one higher than the score's: subtract 1 when the user quotes a bar number from the video.
9. **Checkpoint 2 — their review:** «Готово. В папке video два видео: …_minus.mp4 (минус с нотами) и
   …_plus.mp4 (то же, но с вашей партией, как её играет MuseScore). Посмотрите плюсовое видео и
   скажите словами, что не так — номер такта (он виден на экране) или время в видео.» The user can also
   look at the score in MuseScore (`AMT open "<song>"`).
10. **Corrections:** turn their words into precise notes: bar numbers (video time -> bar: see
    workflow.md), what the user hears vs what is written. Send them **in English** to the same transcriber
    agent with SendMessage: "The player reviewed the score. Bar 13: ... Fix these in <file>.ly, check
    with the tools, and update NOTES.md." When it is done: `AMT import`, `AMT plus`, `AMT video` again.
    Repeat until the user is happy.
11. **Deliver:** tell the user where the files are (`video/` in the song folder; offer to open it:
    `explorer "<folder>"` on Windows) and how to copy the two mp4 files to the tablet.

## Rules
- Do not skip the checkpoints; do not ask about anything else the user cannot judge.
- Never upload anything except to MVSep (separation) and never share their token or files.
- Copyrighted recordings and scores stay on their computer.
- If a command fails, read its message: it says what is missing (run `AMT setup`), MUSESCORE_OPEN,
  NO_TOKEN, METER. `references/workflow.md` has a troubleshooting section. Tell the user in plain words what
  happened and what you do next; do not paste error text at the user.
