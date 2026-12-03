"""Compare a new score version with a reviewed one, bar by bar, using the reviewer's marks.

usage: python -m stem2score.regress REVIEWED_SCORE.txt REVIEW.json NEW_SCORE.txt [--show bad|changed_ok|all]
Prints, per bar: the reviewer's mark + comment, the reviewed line and the new line, and a summary:
  ok bars that changed      (risk: something that was fine may have broken)
  bad bars that changed     (candidates for being fixed: re-review these)
  bad bars unchanged        (not fixed)
Also writes NEW_SCORE.regress.json with the bar lists (used by the review page).
"""
import argparse
import json
import re
from pathlib import Path


def lines(path):
    out = {}
    for raw in open(path):
        line = raw.split("%", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        head, body = line.split(":", 1)
        m = re.match(r"m(\d+)(v2)?$", head.strip())
        n = int(m.group(1))
        out.setdefault(n, ["", ""])[1 if m.group(2) else 0] = " ".join(body.split())
    return out


def norm(l):
    """compare musically: drop doubt flags."""
    return [x.replace("!", "") for x in l]  # ties stay: a removed tie is a re-attack


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("old")
    ap.add_argument("review")
    ap.add_argument("new")
    ap.add_argument("--show", default="bad")
    a = ap.parse_args()
    old, new = lines(a.old), lines(a.new)
    marks = json.load(open(a.review))["marks"]
    res = {"ok_changed": [], "bad_changed": [], "bad_unchanged": [], "ok_unchanged": []}
    for n in sorted(set(old) | set(new)):
        mk = marks.get(str(n), {})
        st = mk.get("status", "")
        changed = norm(old.get(n, ["", ""])) != norm(new.get(n, ["", ""]))
        key = ("bad" if st == "bad" else "ok") + ("_changed" if changed else "_unchanged")
        if n == 0:
            continue
        res[key].append(n)
        show = (a.show == "all") or (a.show == "bad" and st == "bad") or (a.show == "changed_ok" and key == "ok_changed")
        if show:
            print(f"bar {n} [{st or '-'}] {mk.get('comment', '')}")
            print(f"   old: {' | '.join(x for x in old.get(n, ['', '']) if x)}")
            print(f"   new: {' | '.join(x for x in new.get(n, ['', '']) if x)}{'' if changed else '   (unchanged)'}")
    print(f"\nok bars changed: {len(res['ok_changed'])} {res['ok_changed']}")
    print(f"bad bars changed: {len(res['bad_changed'])}   bad bars unchanged: {len(res['bad_unchanged'])} {res['bad_unchanged']}")
    Path(str(a.new) + ".regress.json").write_text(json.dumps(res))


if __name__ == "__main__":
    main()
