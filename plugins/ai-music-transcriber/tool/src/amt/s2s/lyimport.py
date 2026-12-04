"""LilyPond score (e.g. written by an AI transcriber) -> our score text -> MusicXML.

LilyPond itself reports every note through its event listener (exact musical moment, MIDI pitch,
length incl. tuplets, grace notes, ties), so nothing depends on parsing LilyPond syntax.
  - moments are in whole notes from the start of the first measure (the pickup)
  - notes starting and ending together become chords; a note sounding under a longer one that started
    elsewhere goes to voice 2; graces attach to the next main note
usage: python -m stem2score.lyimport SONG.json SCORE.ly OUTDIR
writes OUTDIR/score.txt and OUTDIR/score.musicxml (+ the LilyPond pdf/midi)
"""
import subprocess
import sys
from pathlib import Path

from .grid import load_song
from . import score as S
from .notation import txt_to_musicxml
from ..tools import require



GUARDED_TEMPO = """#(define (format-tempo engraver event)
   (let ((unit (ly:event-property event 'tempo-unit #f))
         (count (ly:event-property event 'metronome-count #f)))
     (if (and (ly:duration? unit) (number? count))
         (print-line engraver "tempo"
                     (/ count (format-moment (ly:duration->moment unit)))))))

"""


def patched_listener(folder):
    """LilyPond's listener with a guarded tempo formatter (a text-only \\tempo or a metronome range has no
    unit/count and crashed it); written into FOLDER."""
    import re
    src = listener().read_text(encoding="utf-8")
    src = re.sub(r"#\(define \(format-tempo engraver event\).*?(?=#\(define \(format-breathe)", GUARDED_TEMPO, src,
                 count=1, flags=re.S)
    out = Path(folder) / "event-listener-amt.ly"
    out.write_text(src, encoding="utf-8")
    return out


def listener():
    """LilyPond's own event-listener.ly (next to the lilypond program: ../share/lilypond/<ver>/ly/)."""
    ly = Path(str(require("lilypond"))).resolve()
    for root in (ly.parent.parent / "share" / "lilypond", Path("/opt/homebrew/share/lilypond"),
                 Path("/usr/share/lilypond"), Path("/usr/local/share/lilypond")):
        hits = sorted(root.glob("*/ly/event-listener.ly"))
        if hits:
            return hits[-1]
    raise SystemExit("event-listener.ly not found in the LilyPond installation")


LY_RHYTHM = ("LY_RHYTHM: the score uses a rhythm finer than the supported grid (32nd notes, 16th/8th triplets, "
             "sextuplets): e.g. quintuplets, 32nd triplets or 64ths. Write those notes with supported values "
             "(or as grace notes) and import again")


def read_events(notes_file):
    notes, last = [], None
    for line in open(notes_file, encoding="utf-8"):
        f = line.rstrip("\n").split("\t")
        mom, kind = f[0], f[1]
        grace = "-" in mom[1:]
        main = float(mom.split("-")[0]) if grace else float(mom)
        if kind == "note":
            pitch, dur = int(f[2]), float(f[4])
            for x in (main, dur):
                if abs(x * 4 * S.TPB - round(x * 4 * S.TPB)) > 0.01:
                    raise SystemExit(LY_RHYTHM)
            last = dict(on=round(main * 4 * S.TPB), dur=round(dur * 4 * S.TPB), p=pitch, grace=grace, tie=False)
            notes.append(last)
        elif kind == "tie" and last is not None:
            last["tie"] = True
    return notes


def build(notes):
    """-> voice-1 events, voice-2 events (score.py event dicts)."""
    graces = [n for n in notes if n["grace"]]
    main = sorted((n for n in notes if not n["grace"]), key=lambda n: (n["on"], -n["p"]))
    # keep the transcriber's own note pieces and ties (a tie into a chord stays a tie)
    joined = sorted((dict(n) for n in main), key=lambda n: (n["on"], -n["p"]))
    v1, v2 = [], []
    for n in joined:
        e = dict(on=n["on"], off=n["on"] + n["dur"], ps=[n["p"]], flag="", gr=[], vel=80, tie=n["tie"])
        host = [x for x in v1 if x["on"] == e["on"] and x["off"] == e["off"]]
        if host:  # a chord note: the chord is tied if any of its notes is
            if n["p"] not in host[0]["ps"]:
                host[0]["ps"].append(n["p"])
            host[0]["tie"] = host[0]["tie"] or n["tie"]
            continue
        if any(x["on"] < e["off"] and x["off"] > e["on"] for x in v1):
            h2 = [x for x in v2 if x["on"] == e["on"] and x["off"] == e["off"]]
            if h2:
                if n["p"] not in h2[0]["ps"]:
                    h2[0]["ps"].append(n["p"])
                h2[0]["tie"] = h2[0]["tie"] or n["tie"]
            elif any(x["on"] < e["off"] and x["off"] > e["on"] for x in v2):
                raise SystemExit(f"LY_VOICES: three different note lengths sound at once around beat {e['on'] / S.TPB:g} "
                                 f"of the score: only two voices are supported. Write it as two voices (tie or "
                                 "shorten the extra note) and import again")
            else:
                v2.append(e)
            continue
        v1.append(e)
    # the melody is the top line: where a voice-2 note sounds above the voice-1 note it overlaps, swap them
    # (only if each still fits its new voice without overlapping anything else there)
    ov = lambda a, b: a["on"] < b["off"] and a["off"] > b["on"]
    changed = True
    while changed:
        changed = False
        for y in list(v2):
            for x in list(v1):
                if ov(x, y) and min(y["ps"]) > max(x["ps"]):
                    if any(ov(y, z) for z in v1 if z is not x) or any(ov(x, z) for z in v2 if z is not y):
                        continue
                    v1.remove(x); v2.remove(y); v1.append(y); v2.append(x)
                    changed = True
                    break
            if changed:
                break
    for g in graces:
        nxt = [x for x in v1 if x["on"] >= g["on"]]
        if nxt:
            min(nxt, key=lambda x: x["on"])["gr"].append(g["p"])
    v1.sort(key=lambda x: x["on"])
    v2.sort(key=lambda x: x["on"])
    return v1, v2


def main():
    song, ly, outdir = sys.argv[1:4]
    from ..engines import check_lilypond_source
    check_lilypond_source(ly)  # the same Scheme guard as every other compile
    cfg, grid = load_song(song)
    od = Path(outdir)
    od.mkdir(parents=True, exist_ok=True)
    import tempfile
    # the event listener APPENDS to its .notes file, so always run in a fresh temporary folder
    with tempfile.TemporaryDirectory() as td:
        base = Path(td) / Path(ly).stem
        lsn = patched_listener(td)
        r = subprocess.run([str(require("lilypond")), f"-dinclude-settings={lsn.as_posix()}", "-o", str(base),
                            str(Path(ly).resolve())], capture_output=True, encoding="utf-8", errors="replace")
        if r.returncode:
            raise SystemExit(f"LilyPond could not read {Path(ly).name}:\n{(r.stderr or r.stdout)[-1500:]}")
        nf = sorted(Path(td).glob(f"{Path(ly).stem}-*.notes"))[0]
        v1, v2 = build(read_events(nf))
    n_beats = int(max(e["off"] for e in v1) / S.TPB) + 4
    grids = S.grids_from_ticks([e["on"] for e in v1 + v2] + [e["off"] for e in v1 + v2], n_beats)
    lines = [f"# imported from {Path(ly).name} (LilyPond) by stem2score/lyimport.py"]
    for m in range(0 if grid.pickup else 1, grid.bars + 1):
        lo = grid.bar_start_beat(m) * S.TPB
        beats = grid.measure_beats(m)
        hi = lo + beats * S.TPB
        try:
            lines.append(f"m{m}: " + " ".join(S.voice_tokens(v1, lo, hi, grids, lo, beats)))
            if any(e["on"] < hi and e["off"] > lo for e in v2):
                lines.append(f"m{m}v2: " + " ".join(S.voice_tokens(v2, lo, hi, grids, lo, beats)))
        except KeyError:
            raise SystemExit(f"bar {m}: " + LY_RHYTHM)
    (od / "score.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    txt_to_musicxml(od / "score.txt", od / "score.musicxml", cfg, grid)
    ng = sum(len(e["gr"]) for e in v1)
    print(f"wrote {od / 'score.txt'} + score.musicxml: {len(v1)} voice-1 events, {len(v2)} voice-2 events, {ng} graces")


if __name__ == "__main__":
    main()
