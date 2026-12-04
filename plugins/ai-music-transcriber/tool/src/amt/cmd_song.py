"""Argument definitions for the song workflow commands (implementations in workflow.py)."""
from . import workflow as W

SONG_HELP = "the song folder (or its name inside the songs folder)"


def add_args(p, name):
    if name == "new":
        p.add_argument("audio", help="the recording (any audio file ffmpeg reads)")
        p.add_argument("--title")
        p.add_argument("--artist")
        p.add_argument("--instrument", default="accordion")
        p.add_argument("--chord-spelling", default="standard", choices=["standard", "german", "german_pure"],
                       help="chord names: standard (B = B natural) or german (H = B natural, as read in "
                            "Russian/German/Central-European practice)")
        p.add_argument("--dir", help="song folder (default: <songs folder>/<title>)")
        p.add_argument("--force", action="store_true")
        return
    if name == "mvsep-token":
        p.add_argument("token", nargs="?", help="save this token (omit to check the saved one)")
        p.add_argument("--ask", action="store_true", help="open a small window where the user pastes the token")
        p.add_argument("--prompt", action="store_true", help="ask for the token in this terminal (hidden input)")
        return
    p.add_argument("song", help=SONG_HELP)
    if name == "separate":
        p.add_argument("--passes", type=int, default=2)
        p.add_argument("--instrument", help="MVSep model by instrument (default: the song's)")
        p.add_argument("--part", help="use an already separated part instead (with --backing)")
        p.add_argument("--backing")
        p.add_argument("--minus", help="subtract this minus (the same recording without the part) instead")
    elif name == "grid":
        p.add_argument("--bpm", type=float)
        p.add_argument("--bar1", type=float, help="time of bar 1's downbeat, seconds")
        p.add_argument("--meter", type=int)
        p.add_argument("--pickup", type=int)
        p.add_argument("--bars", type=int)
    elif name == "draft":
        p.add_argument("--version", default="auto")
        p.add_argument("--no-audio", action="store_true")
    elif name == "refs":
        p.add_argument("files", nargs="*", help="reference scores to add (.mxl, .musicxml, .pdf)")
    elif name == "kit":
        p.add_argument("--trusted", help="the reference file the user trusts most")
    elif name == "import":
        p.add_argument("ly", nargs="?", help="the LilyPond score (default: the newest .ly in ai/)")
    elif name == "open":
        p.add_argument("--which", default="score", choices=["score", "score_with_feel"])
    elif name == "plus":
        p.add_argument("--gain", type=float, default=0.8, help="the part's level relative to the original part")
    elif name == "review":
        p.add_argument("--port", type=int, default=8765, help="serve the page here (0 = only build it)")
    elif name == "video":
        p.add_argument("--draft", help="only bars A-B (a quick check)")
        p.add_argument("--only", choices=["minus", "plus"])


def run(args):
    fn = {"new": W.cmd_new, "status": W.cmd_status, "mvsep-token": W.cmd_token, "separate": W.cmd_separate,
          "grid": W.cmd_grid, "chords": W.cmd_chords, "draft": W.cmd_draft, "refs": W.cmd_refs, "kit": W.cmd_kit,
          "import": W.cmd_import, "open": W.cmd_open, "plus": W.cmd_plus, "video": W.cmd_video,
          "review": W.cmd_review}[args._name]
    return fn(args)
