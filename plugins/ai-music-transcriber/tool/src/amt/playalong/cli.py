"""Command line: python -m playalong (or playalong/run.py) render|check SONG_DIR ..."""
import argparse
import sys


def _bars(s):
    a, _, b = s.partition("-")
    try:
        return int(a), int(b or a)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--bars wants A-B (e.g. 1-10), got {s!r}")


def passthrough(argv):
    return main(argv)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="amt playalong", description="Play-along videos from a song folder.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="render the minus/plus videos (+ score PDF)")
    r.add_argument("song_dir")
    r.add_argument("--bars", type=_bars, help="draft: only bars A-B (from 0 s when A = 1, so the count-in shows)")
    r.add_argument("--only", choices=["minus", "plus"], help="render one of the two videos")
    r.add_argument("--still", nargs=2, metavar=("SECONDS", "OUT.png"), help="write one frame instead of videos")
    r.add_argument("--work", help="intermediates (engravings, synthesized audio); default SONG_DIR/work")
    r.add_argument("--out", help="output folder; default SONG_DIR/video")
    c = sub.add_parser("check", help="load and validate a song folder; print bars, sections and chords")
    c.add_argument("song_dir")
    c.add_argument("--work", help="default SONG_DIR/work (an .mscz score is exported there)")
    args = ap.parse_args(argv)

    if args.cmd == "render":
        from . import build
        still = (float(args.still[0]), args.still[1]) if args.still else None
        build.run(args.song_dir, bars=args.bars, only=args.only, still=still, work=args.work, out=args.out)
    elif args.cmd == "check":
        check(args.song_dir, args.work)
    return 0


def check(song_dir, work=None):
    """Validation without engraving: song.json, timing.json, the score (an .mscz needs one MuseScore
    launch to read), chord symbols with their beats."""
    from pathlib import Path

    from . import chords, score, styles
    from . import song as songmod
    song = songmod.load(song_dir)
    work = Path(work) if work else song.dir / "work"
    for w in song.warnings:
        print("WARNING:", w)
    spath = score.find_score(song.dir, song.score_name)
    xml, _ = score.acquire(spath, work, pdf_style=styles.print_style(song.spelling))
    clean, notes = score.clean(xml)
    errors, warnings = score.validate(clean, song.timing.n, song.timing.meter)
    t = song.timing
    print(f"{song.title} - {song.artist} ({song.instrument}), {song.format}")
    print(f"  score {spath.name}: {len(score.harmonies(clean))} chord symbols; cleaning: {'; '.join(notes) or 'nothing'}")
    print(f"  timing: {t.n} bars, bar 1 at {t.bars[0]['t0']:.3f} s, last bar ends {t.bars[-1]['t1']:.3f} s, "
          f"{sum(1 for b in t.bars if 'beats' in b)} bars with beat times, count-in {len(t.count_in)} clicks, "
          f"end {song.end:.2f} s, fade {t.fade_out} s")
    print("  sections: " + ", ".join(f"{s['name']} {s['first']}-{s['last']}" for s in song.sections))
    by_bar = {}
    for h in score.harmonies(clean):
        by_bar.setdefault(h["bar"], []).append(f"{chords.fallback_display(h, song.spelling)}@{float(h['beat']) + 1:g}")
    print("  chords (best guess before engraving; beat 1-4): " +
          " | ".join(f"{bar}: {' '.join(v)}" for bar, v in sorted(by_bar.items())[:200]))
    for w in warnings:
        print("WARNING:", w)
    for e in errors:
        print("ERROR:", e)
    if errors:
        sys.exit(1)
    print("OK")


if __name__ == "__main__":
    sys.exit(main())
