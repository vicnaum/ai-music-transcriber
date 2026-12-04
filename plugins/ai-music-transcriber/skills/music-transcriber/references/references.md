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
- **The user downloads the chosen scores themselves**: on the score page, Download → **MusicXML** (`.mxl`).
  A rating pop-up may appear after the click (Escape closes it). The file lands in their Downloads folder;
  ask for the paths (or look in Downloads) and pass them to `AMT refs`.
- "Official" (publisher) scores are paid even with Pro: don't buy, don't screenshot paid sheets.
- musescore.com's own audio-to-score converter needs the user to accept terms with a copyright statement and
  converted poorly in our tests: not needed.

## With a browser tool
By default you only find candidates and give the links; the user clicks Download. Drive the user's
logged-in browser yourself (for example with Claude in Chrome) to open the scores and download them only
if the user explicitly asks you to and agrees; then go slowly, one score at a time, only the scores the
user chose. Close pop-ups with Escape. Don't log in for the user.

## Other sources
Printed books or PDFs the user owns: scan/photo → PDF → `AMT refs SONG file.pdf`. IMSLP for public-domain tunes.
