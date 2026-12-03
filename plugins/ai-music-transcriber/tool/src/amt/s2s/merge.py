"""Merge edited sections of a score text into a base score text: every bar present in a section file
replaces that bar (both voices) of the base.
usage: python -m stem2score.merge BASE.txt OUT.txt SECTION.txt [SECTION.txt ...]"""
import re
import sys


def read(path):
    bars, head = {}, []
    for raw in open(path, encoding="utf-8"):
        line = raw.rstrip("\n")
        s = line.split("%", 1)[0].strip()
        if not s or s.startswith("#"):
            if not bars:
                head.append(line)
            continue
        m = re.match(r"^m(\d+)(v2)?:", s)
        bars.setdefault(int(m.group(1)), {})[2 if m.group(2) else 1] = s
    return head, bars


def main():
    base, out = sys.argv[1], sys.argv[2]
    head, bars = read(base)
    for sec in sys.argv[3:]:
        _, sb = read(sec)
        for n, voices in sb.items():
            bars[n] = voices
        print(f"{sec}: {len(sb)} bars")
    lines = head + [bars[n][v] for n in sorted(bars) for v in (1, 2) if v in bars[n]]
    open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("wrote", out)


if __name__ == "__main__":
    main()
