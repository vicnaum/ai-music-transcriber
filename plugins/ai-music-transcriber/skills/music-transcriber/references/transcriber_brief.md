# Transcribe the {{INSTRUMENT}} part of this recording as a proper score

You are a professional music transcriber and arranger with strong music theory. Write the definitive
score of the {{INSTRUMENT}} part of this recording, for a professional {{INSTRUMENT}} player to read
and play along with the backing track.

The goal: **as close as possible to what the player plays, but written as a properly structured
score**, the way the published scores of this tune are written:
- phrases and accents in their natural places
- strong melody notes on the strong beats
- repeated material written consistently

Keep this player's own ornaments, fills, small improvisations and variations, notated cleanly inside
that structure. The score must sound right when played **straight** (exactly as written, no swing or
feel) against the backing. The recording's feel is added afterwards from hidden tempo marks; do not
write the groove into the rhythm (no untied anticipations, no bars starting with rests where the player
really plays on the beat).

You're the expert here. Decide yourself how to use the material below, check your own work against the
recording, and use subagents if that helps. You may add notes the detector missed (for example a proper
second voice) when the music needs them. There is no limit on the length of your notes.

## The recording
`SONG` below stands for the song folder: the folder that contains the `ai/` folder this brief is in
(you were given the brief's path). Write its full path wherever `SONG` appears in a command or a path.
`AMT` stands for the tool's command prefix you were given with your task (`uv run --no-project --python
3.12 "<plugin folder>/tool/amt.py"`); write it out in full in every command.
- The {{INSTRUMENT}} alone (separated stem): `{{STEM}}`
- The backing track (everything else): `{{BACKING}}`
- Song facts:
  - {{KEY}}, {{METER}}, {{TEMPO}}
  - {{PICKUP}}
  - {{BARS}} bars
- Form:
{{FORM}}

## Material (in `SONG/ai/`)
- `inputs/recording_notes.json`: what the note detector heard in the stem, in seconds (`s`, `e`,
  `p` = MIDI pitch, `vel` 25–120 = loudness, `kind` mel / grace / harm (second voice), `flag` "!" =
  doubtful). Very good on pitches, decent on onsets and ornaments. It is a *performance*, not a score.
- `inputs/recording_notes_per_bar.md`: the same notes as a per-bar table with beat positions and chords.
- `inputs/recording_notes_raw.mid`: the same as MIDI (real timing and velocities).
- `inputs/backing_transcribed.mid`: an automatic transcription of the backing (bass, chords). Use it for
  harmony and phrasing; `AMT tool midi-dump "SONG" "SONG/ai/inputs/backing_transcribed.mid" 1 8`
  prints it bar by bar.
- `inputs/chords_per_bar.json`: chords per bar (half-bar resolution), detected from the backing.
- `inputs/automatic_score.musicxml` and `.ly`: our automatic pipeline's score of the stem. Faithful in
  pitch, mechanical in rhythm. Use it or ignore it.
- `skeleton.ly`: an empty LilyPond score with the right key, meter, pickup, every bar with its bar check
  and `% bar N` comment, section labels and 4-bar line breaks. Start from it if you like.
- References (published arrangements; how this tune is normally written: phrase shapes, where the long
  notes and anticipations sit, harmonic rhythm). They are references, not the target: the player's
  version (octaves, fills, ornaments, variations) wins where the recording clearly shows it.
{{REFS}}
  {{TRUSTED}} `SONG/refs/refs_dump.txt` has them as text (chords + top line per measure).

## Tools (ready-made; all positions are bar/beat on the song's grid; bar 0 = the pickup)
Run them as `AMT tool NAME "SONG" ...` (in PowerShell or bash):
- `grid-check` — is the grid right? backing onsets vs the grid per 8-bar block (constant lag / drift)
- `offsets` — where melody onsets sit vs the 8th / 16th / triplet grids: "8ths or triplets?", how laid back
- `bars A B` — the detected notes per bar; `view A B` — pitch runs, onset peaks, loudness per 16th
- `choruses --period 32 --first 5` — the same tune-bar of every chorus side by side (what repeats, what varies)
- `figure-fit 6,22,38 3 5` — one figure in several bars: onset means/spread, error of the 8th vs triplet reading
- `cqt A B out.png [--score your.ly]` — spectrogram with the grid, detected notes (cyan melody, lime grace,
  yellow 2nd voice) and optionally your score's notes (white); `cqt-all OUTDIR --per 4 [--score your.ly]`
- `pitch-energy A B E4 A#4` — dB of given pitches per 8th in the stem vs the backing (is it the
  {{INSTRUMENT}} or leakage?)
- `fine-spec BAR BEAT0 BEAT1 C5 E4` — long-FFT levels in a short window (hidden second voice, the octave
  of a grace, semitone clusters a 12-bin CQT fakes)
- `ref-dump refs/FILE.mxl --transpose N` — a reference per measure as beat:pitch/dur (no song argument)
- `check your.ly` — compile -> match your notes against the detected notes -> render and compare chroma
  per bar with the stem -> list bars whose beat 1 is silent in your score while the stem plays -> prints
  only the worst bars, draws overlay images for them (`check/`) and writes mp3s to listen to (your score
  with the backing, alone, and original-left / score-right).
- `render your.ly PREFIX` — just the audio renders.
Also available: `lilypond` and `musicxml2ly` (`AMT doctor` shows their paths), and your own Python
scripts (music21, pretty_midi, librosa, numpy, soundfile, matplotlib are installed) run with
`AMT py script.py ARGS`. The tools above cover most needs. Put your scratch files in `ai/work/`.

## Methods that produced the best score so far (suggestions, not rules)
1. Read everything first: the per-bar table, chords, all references, the automatic draft.
2. Check the grid before trusting it (`grid-check`), then `offsets`: 8ths or triplets, how laid back.
3. Line up the repeats (`choruses`): what is identical is the tune; what differs is the player's variation.
4. Study one or two trusted references in code (`ref-dump`, transposed to the song's key) as the
   rhythm skeleton. Test a reference figure against the player (`figure-fit`) before copying it; write
   what fits and note the textbook alternative.
5. Look at the audio for doubtful bars: `cqt` images, `pitch-energy`, `fine-spec`.
6. Write the whole score in one go, then verify with `check` and fix the bars it lists; redraw the
   overlay images for those bars; make sure no bar starts silent where the player plays (`check` lists them).
7. Notation that worked: melody on 8ths like the published scores; 16ths only for runs, turns and held
   anticipations; triplets and sextuplets only where every onset fits its slot (within ~0.1 beat).
   Repeated figures written identically unless the recording clearly differs. A detector split of one
   held note -> a tie; a re-attack only with a loudness dip and return. Graces: one note
   `\acciaccatura`, a two-note slide `\grace { c16 cis16 }`. Two voices only where two pitches clearly
   sound together (sixths, thirds, a held note under the melody); left-hand / accompaniment notes in the
   stem are not written (one treble staff). Spelling: sharps rising, flats falling, by key. Write the
   part as it sounds; low passages may use 8vb (an 8vb line must not end on a tie).
8. Doubt is written down, never hidden: list every simplified bar, alternative reading, and dropped or
   added note by bar number in NOTES.md.

## Deliverables (in `SONG/ai/`)
1. **`{{SLUG}}.ly`** (LilyPond):
   - one staff, treble clef, `\key {{LYKEY}}` (LilyPond spelling), `\time {{METER}}`, a `\tempo`
   - {{PARTIAL}}exactly {{BARS}} bars
   - a bar check `|` and a `% bar N` comment at every bar line; `\barNumberCheck #N` at section starts
   - `{{WHOLE}}` for silent bars; `\sectionLabel` + `\bar "||"` at sections
   - two voices as `<< { \voiceOne … } \new Voice { \voiceTwo … } >> \oneVoice`
   - layout in a separate `\new Devnull { \breaks }` (4 bars = one phrase per line), deletable
   - a `\midi { }` block, `midiInstrument` set (GM program {{GM}})
   - compiles cleanly with no bar-check warnings (`check` compiles it)
   Pitfalls seen before: an unterminated tie across a bar; `\b` is a reserved name; LilyPond MIDI time 0
   is the pickup's start (the tools handle that).
   Plain notation only: the tools refuse to compile a score whose Scheme code (`#(...)`, `$(...)`) could
   run programs or touch files (`system`, `open-file`, `load`, `getenv`, `ly:gulp-file`, ...), and any
   `\include` other than LilyPond's own language files. Ordinary overrides and markup are fine.
2. **`NOTES.md`**: how you worked, the main decisions (structure, notation conventions), a "Feel"
   section (micro-timing that is NOT written: laid back, pushed), and every place where you're unsure,
   by bar number.
3. **`sections.json`**: the form as `{"1": "Intro", "5": "Chorus 1", ...}` (first bar of each section),
   if the form above is missing or you see it differently.

Work only inside `SONG/ai/`; don't modify other files. Delete nothing you didn't create.
