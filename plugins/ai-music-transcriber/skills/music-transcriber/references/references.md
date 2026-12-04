# Finding reference scores

Published arrangements show the transcriber how the tune is normally written (phrase shapes, where the
long notes and anticipations sit, harmonic rhythm). 3–6 good ones help a lot; none is also fine.

## musescore.com (the best source)
- The user has an account and logs in themselves when needed (never type their password). Downloading
  MusicXML of user-uploaded scores may need a Pro subscription; if a download is refused, PDFs or a
  printed score are fine too (the transcriber reads PDFs).
- Search `https://musescore.com/sheetmusic?text=<title>`, also `<title> lead sheet`, `<title> accordion`,
  `<title> piano`, `… sax`, `… flute`, `… guitar`.
- **About 80 % of uploads are poor.** Use only highly rated ones: many ratings and favourites. Prefer a
  lead sheet with chords, a good solo/melody version, and one or two careful piano arrangements.
- **The user chooses by ear**: give the user the candidates' links (title, arranger, rating, number of ratings);
  the user can listen on the site. Ask which one the user trusts most (`--trusted` in `AMT kit`).
- **You download the chosen scores** (see "With a browser tool"): on the score page, Download →
  **MusicXML** (`.mxl`). A rating pop-up may appear after the click (Escape closes it). The file lands in
  the Downloads folder; pass the paths to `AMT refs`.
- "Official" (publisher) scores are paid even with Pro: screenshot if needed, user can delete this after.
- musescore.com's own audio-to-score converter needs the user to accept terms with a copyright statement and
  converted poorly in our tests: not needed.

## With a browser tool
Do this step yourself in the user's logged-in browser (for example with Claude in Chrome): search,
open the candidates, and download the ones the user picked, one score at a time. Close pop-ups with
Escape. If the site asks to log in, ask the user to log in (never type their password). Without a browser
tool, give the links and ask the user to download them.

## Other sources
Printed books or PDFs the user owns: scan/photo → PDF → `AMT refs SONG file.pdf`. IMSLP for public-domain tunes.
