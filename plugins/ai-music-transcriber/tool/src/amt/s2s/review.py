"""Stage 4: the bar-by-bar review page (notation, play original / new / previous, mark + comment).

usage: python -m stem2score.review SONG.json --version v4 [--prev v3 --prev-score OLD.txt --prev-review REVIEW.json
                                                           --prev-audio OLD.mp3] [--serve PORT]
Writes out_dir/<version>/review/ (index.html + audio). Marks are saved to review/review.json by the
local server (python -m stem2score.serve DIR PORT) and kept in the browser.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from .grid import load_song

HTML = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Review __VERSION__ — bar by bar</title>
<style>
 body { font-family: -apple-system, Helvetica, sans-serif; margin: 0; background: #f4f4f4; }
 #top { position: sticky; top: 0; z-index: 5; background: #fff; border-bottom: 1px solid #ccc; padding: 8px 14px;
        display: flex; gap: 16px; align-items: center; flex-wrap: wrap; font-size: 14px; }
 #top b { font-size: 16px; }
 .row { display: grid; grid-template-columns: 70px minmax(300px, 1fr) 250px 330px; gap: 10px; align-items: center;
        background: #fff; margin: 6px 10px; padding: 6px 10px; border-radius: 6px; border-left: 6px solid #ddd; }
 .row.bad { border-left-color: #e0001b; background: #fff3f3; }
 .row.ok { border-left-color: #2a9d3a; }
 .row.playing { box-shadow: 0 0 0 2px #3b82f6; }
 .num { font-size: 22px; font-weight: 700; } .sec { font-size: 11px; color: #888; }
 .svg svg { max-width: 100%; height: auto; }
 .btns button { font-size: 13px; padding: 5px 8px; margin: 2px; cursor: pointer; }
 .mark label { font-size: 14px; margin-right: 10px; cursor: pointer; }
 .mark textarea { width: 100%; height: 38px; font-size: 13px; margin-top: 4px; box-sizing: border-box; }
 #saved { color: #2a9d3a; font-size: 12px; }
 .prev { font-size: 12px; color: #555; margin-top: 2px; } .prev.bad { color: #b00000; } .prev.ok { color: #2a7d3a; }
 .hidden { display: none; }
</style></head>
<body>
<div id="top">
 <b>__TITLE__ — __VERSION__ vs original, bar by bar</b>
 <span>Play buttons play the bar (from just before it). <i>orig → __VERSION__</i> plays the original, then the transcription.</span>
 <label><input type="checkbox" id="ctx"> 1 bar of lead-in</label>
 <label title="plays original then new for each visible bar, one after another"><input type="checkbox" id="auto"> autoplay</label>
 <span style="color:#666">keys: Space play · N next · P previous · Esc stop</span>
 <label>show <select id="filter"><option value="prevbad">1. bars that were bad last time</option>
   <option value="changed">2. bars that were ok but changed</option><option value="focus">1 + 2</option>
   <option value="all">all bars</option><option value="bad">only marked bad (this round)</option></select></label>
 <span id="count"></span>
 <button id="copy">copy all marks as text</button>
 <span id="saved"></span>
</div>
<div id="rows"></div>
<script src="verovio-toolkit-wasm.js"></script>
<script>
const XML = __XML__;
const VERSION = "__VERSION__";
const BARS = __BARS__;  // bar n -> [start_s, end_s]
const SECTIONS = __SECTIONS__;
const LAST = __LAST__;
const PICKUP = __PICKUP__;
const PREV = __PREV__;   // previous review: bar -> {status, comment}
const FOCUS = __FOCUS__; // bars to look at first (previously bad + changed ok bars)
const PREVVER = "__PREVVER__";
let marks = JSON.parse(localStorage.getItem("review_" + document.title) || "{}");
const audio = {};
async function loadAudio(name, file) {
  const a = new Audio();
  if (location.protocol.startsWith("http")) { a.src = URL.createObjectURL(await (await fetch(file)).blob()); }
  else a.src = file;
  audio[name] = a;
}
Promise.all([loadAudio("orig", "original_stem.mp3"), loadAudio("tr", "transcription.mp3")].concat(PREVVER ? [loadAudio("prev", "previous.mp3")] : []));
let stopTimer = null, playingRow = null;
function stopAll() { Object.values(audio).forEach(a => a.pause()); clearTimeout(stopTimer);
  if (playingRow) playingRow.classList.remove("playing"); playingRow = null; }
function playSeg(name, n, then) {
  const [bs, be] = BARS[n];
  const pre = document.getElementById("ctx").checked ? (be - bs) : 0.25;
  const t0 = Math.max(0, bs - pre), t1 = be + 0.15;
  const a = audio[name]; if (!a) return;
  a.currentTime = t0; a.play();
  stopTimer = setTimeout(() => { a.pause(); if (then) then(); else stopAll(); }, (t1 - t0) * 1000);
}
function play(kind, n, row) {
  stopAll(); playingRow = row; row.classList.add("playing");
  if (kind === "orig") playSeg("orig", n);
  else if (kind === "tr") playSeg("tr", n);
  else if (kind === "prev") playSeg("prev", n);
  else playSeg("orig", n, () => setTimeout(() => playSeg("tr", n, () => {
    stopAll();
    if (document.getElementById("auto").checked) setTimeout(() => goto(cur + 1, true), 600);
  }), 400));
}
function save() {
  localStorage.setItem("review_" + document.title, JSON.stringify(marks));
  updateCount();
  if (location.protocol.startsWith("http")) {
    fetch("save", { method: "POST", body: JSON.stringify({ version: VERSION, marks }) })
      .then(() => { document.getElementById("saved").textContent = "saved " + new Date().toLocaleTimeString(); })
      .catch(() => { document.getElementById("saved").textContent = "saved in browser only"; });
  }
}
function updateCount() {
  const bad = Object.entries(marks).filter(([k, v]) => v.status === "bad").length;
  const ok = Object.entries(marks).filter(([k, v]) => v.status === "ok").length;
  document.getElementById("count").textContent = `bad: ${bad} · ok: ${ok} · unmarked: ${LAST - bad - ok}`;
}
function asText() {
  return Object.keys(marks).map(Number).sort((a, b) => a - b).filter(n => marks[n].status || marks[n].comment)
    .map(n => `bar ${n}: ${marks[n].status || "-"}${marks[n].comment ? " — " + marks[n].comment : ""}`).join("\n");
}
document.getElementById("copy").onclick = () => { navigator.clipboard.writeText(asText()); alertish("copied"); };
function alertish(t) { document.getElementById("saved").textContent = t; }
function applyFilter() {
  const f = document.getElementById("filter").value;
  document.querySelectorAll(".row").forEach(r => {
    const n = +r.dataset.n;
    const wasBad = (PREV[n] || {}).status === "bad";
    const show = f === "all" || (f === "focus" && FOCUS.includes(n)) || (f === "bad" && r.classList.contains("bad"))
      || (f === "prevbad" && wasBad) || (f === "changed" && FOCUS.includes(n) && !wasBad);
    r.classList.toggle("hidden", !show);
  });
}
document.getElementById("filter").onchange = applyFilter;
// keyboard: Space = original then new for the current bar, N / P = next / previous bar, Esc = stop;
// "autoplay" walks through the visible bars one after another
let cur = 0;
function visibleRows() { return [...document.querySelectorAll(".row")].filter(r => !r.classList.contains("hidden")); }
function goto(k, andPlay) {
  const rows = visibleRows(); if (!rows.length) return;
  cur = Math.max(0, Math.min(rows.length - 1, k));
  const r = rows[cur]; r.scrollIntoView({ block: "center", behavior: "smooth" });
  if (andPlay) play("both", +r.dataset.n, r);
}
document.addEventListener("keydown", e => {
  if (e.target.tagName === "TEXTAREA") return;
  if (e.code === "Escape") { stopAll(); document.getElementById("auto").checked = false; }
  else if (e.code === "KeyN") goto(cur + 1, true);
  else if (e.code === "KeyP") goto(cur - 1, true);
  else if (e.code === "Space") { e.preventDefault(); goto(cur, true); }
});
document.getElementById("auto").onchange = e => { if (e.target.checked) goto(cur, true); };

function buildRows() {
  const rows = document.getElementById("rows");
  for (let n = 1; n <= LAST; n++) {
    const m = marks[n] || {};
    const sec = SECTIONS[n] ? `<div class="sec">${SECTIONS[n]}</div>` : "";
    const pv = PREV[n] || {};
    const prevTxt = pv.status ? `<div class="prev ${pv.status}">${PREVVER}: ${pv.status}${pv.comment ? " — " + pv.comment : ""}</div>` : "";
    rows.insertAdjacentHTML("beforeend", `
     <div class="row ${m.status || ""}" id="r${n}" data-n="${n}">
      <div><div class="num">${n}</div>${sec}</div>
      <div><div class="svg" id="s${n}">…</div>${prevTxt}</div>
      <div class="btns">
        <button data-k="orig">▶ original</button><button data-k="tr">▶ ${VERSION}</button><br>
        <button data-k="both">▶ orig → ${VERSION}</button>${PREVVER ? `<button data-k="prev">▶ __PREVAUD__</button>` : ""}<button data-k="stop">■</button>
      </div>
      <div class="mark">
        <label><input type="radio" name="st${n}" value="ok" ${m.status === "ok" ? "checked" : ""}> ok</label>
        <label><input type="radio" name="st${n}" value="bad" ${m.status === "bad" ? "checked" : ""}> bad</label>
        <label><input type="radio" name="st${n}" value="" ${!m.status ? "checked" : ""}> –</label>
        <textarea placeholder="comment (what is wrong?)">${m.comment || ""}</textarea>
      </div>
     </div>`);
  }
  rows.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    const row = b.closest(".row"); const n = +row.dataset.n;
    cur = visibleRows().indexOf(row);
    if (b.dataset.k === "stop") stopAll(); else play(b.dataset.k, n, row);
  });
  rows.addEventListener("change", e => {
    const row = e.target.closest(".row"); if (!row) return; const n = +row.dataset.n;
    marks[n] = marks[n] || {};
    if (e.target.type === "radio") {
      marks[n].status = e.target.value;
      row.classList.remove("ok", "bad"); if (e.target.value) row.classList.add(e.target.value);
    }
    save();
  });
  let tmr = null;
  rows.addEventListener("input", e => {
    if (e.target.tagName !== "TEXTAREA") return;
    const row = e.target.closest(".row"); const n = +row.dataset.n;
    marks[n] = marks[n] || {}; marks[n].comment = e.target.value;
    if (e.target.value && !marks[n].status) {
      marks[n].status = "bad"; row.classList.add("bad");
      row.querySelector('input[value="bad"]').checked = true;
    }
    clearTimeout(tmr); tmr = setTimeout(save, 600);
  });
  updateCount();
  if (!Object.keys(PREV).length) document.getElementById("filter").value = "all";  // first review: everything
  applyFilter();
}
buildRows();

let tk = null;
function initVrv() {
  if (tk) return;
  tk = new verovio.toolkit();
  tk.setOptions({ scale: 75, adjustPageHeight: true, adjustPageWidth: true, breaks: "none", header: "none",
                  footer: "none", pageMarginLeft: 20, pageMarginRight: 20, pageMarginTop: 10, pageMarginBottom: 10 });
  tk.loadData(XML);
  // bar n = measure position n+1 (the pickup measure is position 1); render bars as they scroll into view
  const io = new IntersectionObserver(ents => {
    ents.forEach(en => {
      if (!en.isIntersecting) return;
      const el = en.target; const n = +el.id.slice(1);
      if (el.dataset.done) return; el.dataset.done = 1;
      tk.select({ measureRange: `${n + PICKUP}-${n + PICKUP}` }); tk.redoLayout();
      el.innerHTML = tk.renderToSVG(1);
      io.unobserve(el);
    });
  }, { rootMargin: "600px" });
  document.querySelectorAll(".svg").forEach(el => io.observe(el));
}
verovio.module.onRuntimeInitialized = initVrv;
(function wait() { if (tk) return;
  if (verovio.module.calledRun || verovio.module.HEAPU8) { try { initVrv(); return; } catch (e) { tk = null; } }
  setTimeout(wait, 150); })();
</script>
</body></html>
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("--version", required=True)
    ap.add_argument("--prev", default="")
    ap.add_argument("--prev-score", default=None)
    ap.add_argument("--prev-review", default=None)
    ap.add_argument("--prev-audio", default=None)
    ap.add_argument("--prev-audio-label", default=None, help="label of the previous-audio button (default: --prev)")
    a = ap.parse_args()
    cfg, grid = load_song(a.song)
    od = Path(cfg["out_dir"]) / a.version
    rd = od / "review"
    rd.mkdir(parents=True, exist_ok=True)
    from ..tools import require as _req
    vrv = Path(str(_req("verovio")))
    shutil.copy(vrv, rd / vrv.name)
    from .audio import render, stem_mp3
    if not (rd / "original_stem.mp3").exists():
        stem_mp3(cfg["stem"], rd / "original_stem.mp3")
    render(od / "quantized.mid", cfg["stem"], rd / "transcription.mp3")
    if a.prev_audio:
        shutil.copy(a.prev_audio, rd / "previous.mp3")
    prev, focus = {}, list(range(1, grid.bars + 1))
    if a.prev_review:
        prev = json.load(open(a.prev_review))["marks"]
    if a.prev_score and a.prev_review:
        from .regress import lines, norm
        old, new = lines(a.prev_score), lines(od / "score.txt")
        focus = [n for n in range(1, grid.bars + 1)
                 if prev.get(str(n), {}).get("status") == "bad" or norm(old.get(n, ["", ""])) != norm(new.get(n, ["", ""]))]
    bars = {n: [grid.bar_time(n), grid.bar_time(n + 1)] for n in range(0 if grid.pickup else 1, grid.bars + 1)}
    xml = (od / "score.musicxml").read_text(encoding="utf-8")
    import html as _html

    def js(v):  # JSON that cannot close the <script> element
        return json.dumps(v).replace("</", "<\\/").replace("<!--", "<\\!--")
    page = (HTML.replace("__XML__", js(xml)).replace("__BARS__", js(bars)).replace("__SECTIONS__", js(cfg.get("sections", {})))
            .replace("__PREV__", js(prev)).replace("__FOCUS__", js(focus))
            .replace("__LAST__", str(int(grid.bars))).replace("__PICKUP__", "1" if grid.pickup else "0")
            .replace("__VERSION__", _html.escape(a.version)).replace("__PREVVER__", _html.escape(a.prev))
            .replace("__PREVAUD__", _html.escape(a.prev_audio_label or a.prev))
            .replace("__TITLE__", _html.escape(cfg.get("title", ""))))
    (rd / "index.html").write_text(page, encoding="utf-8")
    print(f"wrote {rd / 'index.html'}  (focus: {len(focus)} bars)")


if __name__ == "__main__":
    main()
