"""MuseScore 4 batch runner.

Every MuseScore launch shows up on a Mac desktop, so work is batched into job files
(`mscore -S STYLE -r DPI -j job.json`). What a job entry can carry (MuseScore 4.7.5,
src/converter/internal/convertercontroller.cpp): "in", "out" (one path or a list - each listed
output becomes its own conversion that re-loads the score), "transpose", "page", "visibleParts",
"copyright", "tracksDiff". There is NO per-entry style: -S (and -r) apply to the whole launch,
so work that needs different styles needs separate launches. SVG/PNG outputs are written page by
page as NAME-1.svg, NAME-2.svg, ...; .mpos/.pdf/.musicxml/.mscz as named.
"""
import json
import subprocess
import time
from pathlib import Path

from . import config

LAUNCHES = []  # (seconds, job path, number of outputs) of every launch in this process


def run_job(job_dir, entries, style=None, dpi=None, name="job"):
    """Run one MuseScore launch for all entries [{"in": path, "out": [paths]}].
    Writes job_dir/NAME.json and NAME.log. Raises SystemExit (with MuseScore's error text) if the
    launch fails or an expected output is missing."""
    job_dir = Path(job_dir)
    job_dir.mkdir(parents=True, exist_ok=True)
    job = [{"in": str(e["in"]), "out": [str(o) for o in e["out"]]} for e in entries]
    for e in job:  # MuseScore doesn't create output folders (an .mscz save fails silently)
        for o in e["out"]:
            Path(o).parent.mkdir(parents=True, exist_ok=True)
    jpath = job_dir / f"{name}.json"
    jpath.write_text(json.dumps(job, indent=1))
    cmd = [config.mscore()]
    if style:
        cmd += ["-S", str(style)]
    if dpi:
        cmd += ["-r", str(dpi)]
    cmd += ["-j", str(jpath)]
    from ..engines import mscore_running
    if mscore_running():
        raise SystemExit("MUSESCORE_OPEN: MuseScore is open; its command line hangs while it runs. "
                         "Close MuseScore (save your work first) and run the command again.")
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=config.mscore_env(), timeout=3600,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        raise SystemExit(f"MuseScore did not finish within an hour (job {jpath}); close any MuseScore window and retry")
    dt = time.time() - t0
    LAUNCHES.append((dt, str(jpath), sum(len(e["out"]) for e in job)))
    (job_dir / f"{name}.log").write_text(f"$ {' '.join(cmd)}\nexit {r.returncode}, {dt:.1f} s\n"
                                         f"--- stdout\n{r.stdout}\n--- stderr\n{r.stderr}")
    missing = [o for e in job for o in e["out"] if not output_exists(o)]
    if r.returncode or missing:
        raise SystemExit(f"MuseScore failed (exit {r.returncode}; {len(missing)} outputs missing, e.g. "
                         f"{missing[:3]}); log: {job_dir / (name + '.log')}\n{r.stderr[-1500:]}")
    return dt


def page_files(out):
    """The files MuseScore wrote for an output path: NAME-1.ext, NAME-2.ext ... for svg/png
    (page by page), else the path itself."""
    p = Path(out)
    if p.suffix.lower() in (".svg", ".png"):
        return sorted(p.parent.glob(f"{p.stem}-*{p.suffix}"),
                      key=lambda q: int(q.stem.rsplit("-", 1)[1]) if q.stem.rsplit("-", 1)[1].isdigit() else 0)
    return [p] if p.exists() else []


def output_exists(out):
    return bool(page_files(out))


def summary():
    n = len(LAUNCHES)
    return f"{n} MuseScore launch{'es' if n != 1 else ''} ({sum(d for d, _, _ in LAUNCHES):.0f} s, " \
           f"{sum(k for _, _, k in LAUNCHES)} outputs)"
