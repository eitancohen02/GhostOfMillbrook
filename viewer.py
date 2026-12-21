"""Log viewer: turns Millbrook run logs (JSON Lines) into readable HTML pages.

    uv run viewer.py                     # index of all runs in logs/, opens in the browser
    uv run viewer.py logs/run-....jsonl  # one run
    uv run viewer.py --latest            # the newest run
    uv run viewer.py --no-open           # only write the pages (into views/)

Each run page has the cast, the key moments, and a filterable timeline: by kind, by
person, by day, by text, with routine comings-and-goings and perceptions hidden at
first. Secrets (the murderer's own actions) stay hidden until "show secrets" is ticked.
Pages are self-contained: no server, and they can be sent to a partner as one file.
"""

import argparse
import html
import json
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOGS = ROOT / "logs"
VIEWS = ROOT / "views"


# --- reading ------------------------------------------------------------------
def read_log(path):
    entries, bad = [], 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                bad += 1   # e.g. the last line of a run still being written
    return entries, bad


def summarize(path, entries):
    first = entries[0] if entries else {}
    last = entries[-1] if entries else {}
    setup = [e for e in entries if e.get("cause") == "setup" and e.get("person")]
    secret_setup = next((e for e in entries if e.get("cause") == "setup" and e.get("murderer")), None)
    end = next((e for e in reversed(entries) if "run ends" in e.get("text", "")), None)
    kills = sum(1 for e in entries if e.get("cause") == "murder attempt" and e.get("outcome") == "killed")
    models = [e for e in entries if e.get("kind") == "model"]
    cost = sum(float(e.get("estimated_cost_usd") or e.get("cost_usd") or e.get("cost") or 0) for e in models)
    tokens = sum(int(e.get("input_tokens") or 0) + int(e.get("output_tokens") or 0) for e in models)
    kinds = {}
    for e in entries:
        kinds[e.get("kind", "?")] = kinds.get(e.get("kind", "?"), 0) + 1
    return {
        "file": path.name,
        "seed": first.get("seed"),
        "residents": first.get("residents") or len(setup),
        "start": first.get("clock", ""),
        "end": last.get("clock", ""),
        "turns": last.get("turn", 0),
        "started_at": first.get("time", ""),
        "outcome": (end or {}).get("cause") or "unfinished",
        "kills": kills,
        "murderer": secret_setup.get("murderer") if secret_setup else None,
        "motive": secret_setup.get("motive") if secret_setup else None,
        "whispers": sum(1 for e in entries if e.get("kind") == "person" and e.get("action") == "whisper"),
        "model_calls": len(models),
        "tokens": tokens,
        "cost": round(cost, 4),
        "kinds": kinds,
        "entries": len(entries),
    }


# --- writing ------------------------------------------------------------------
def safe_json(data):
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def build_run_page(path):
    entries, bad = read_log(path)
    meta = summarize(path, entries)
    meta["bad_lines"] = bad
    page = RUN_TEMPLATE.replace("__TITLE__", html.escape(path.stem)) \
                       .replace("__META__", safe_json(meta)) \
                       .replace("__ENTRIES__", safe_json(entries)) \
                       .replace("__STYLE__", STYLE)
    VIEWS.mkdir(exist_ok=True)
    out = VIEWS / f"{path.stem}.html"
    out.write_text(page, encoding="utf-8")
    return out, meta


def build_index(paths):
    runs = []
    for path in paths:
        out = VIEWS / f"{path.stem}.html"
        if not out.exists() or out.stat().st_mtime < path.stat().st_mtime:
            out, meta = build_run_page(path)
        else:
            meta = summarize(path, read_log(path)[0])
        meta["page"] = out.name
        meta["mtime"] = path.stat().st_mtime
        runs.append(meta)
    runs.sort(key=lambda r: r["mtime"], reverse=True)
    page = INDEX_TEMPLATE.replace("__RUNS__", safe_json(runs)).replace("__STYLE__", STYLE)
    VIEWS.mkdir(exist_ok=True)
    out = VIEWS / "index.html"
    out.write_text(page, encoding="utf-8")
    return out


def open_in_browser(path):
    """Open a file in the default browser; on WSL, in the Windows browser."""
    try:
        is_wsl = "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        is_wsl = False
    if is_wsl and shutil.which("wslpath") and shutil.which("explorer.exe"):
        win = subprocess.run(["wslpath", "-w", str(path)], capture_output=True, text=True).stdout.strip()
        subprocess.run(["explorer.exe", win])   # explorer returns 1 even when it worked
    else:
        webbrowser.open(path.as_uri())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log", nargs="?", help="a run's .jsonl file (default: an index of all runs)")
    ap.add_argument("--latest", action="store_true", help="view the newest run")
    ap.add_argument("--no-open", action="store_true", help="write the pages without opening a browser")
    args = ap.parse_args()

    logs = sorted(LOGS.glob("run-*.jsonl"), key=lambda p: p.stat().st_mtime)
    if args.log:
        target, _ = build_run_page(Path(args.log).resolve())
    elif args.latest:
        if not logs:
            sys.exit("No logs yet in logs/.")
        target, _ = build_run_page(logs[-1])
    else:
        if not logs:
            sys.exit("No logs yet in logs/.")
        target = build_index(logs)
    print(f"Wrote {target.relative_to(ROOT) if target.is_relative_to(ROOT) else target}")
    if not args.no_open:
        open_in_browser(target)


# --- page templates ---------------------------------------------------------------
STYLE = r"""
:root {
  --bg: #16141c; --panel: #221f2b; --edge: #3a3448; --text: #e8e2d4; --dim: #968f86;
  --event: #d6c48c; --perceive: #aaaaaa; --message: #e8e2d4; --think: #96c8ff;
  --person: #ba8cff; --error: #ff6e64; --wake: #7fd6c2; --tool: #f0a35a; --model: #8fa8ff;
  --decide: #e6d36a; --memory: #c9a0dc; --secret: #ff5a5a;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 14px/1.45 system-ui, "Segoe UI", sans-serif; }
a { color: #c6a8ff; }
header { padding: 14px 22px; background: var(--panel); border-bottom: 2px solid var(--edge); }
header h1 { margin: 0 0 4px; font-size: 20px; }
.stats { display: flex; flex-wrap: wrap; gap: 8px 18px; color: var(--dim); }
.stats b { color: var(--text); font-weight: 600; }
.wrap { display: grid; grid-template-columns: 330px 1fr; gap: 0; min-height: calc(100vh - 80px); }
aside { background: var(--panel); border-right: 2px solid var(--edge); padding: 14px 16px; overflow: auto; max-height: calc(100vh - 80px); position: sticky; top: 0; }
aside h2 { font-size: 13px; text-transform: uppercase; letter-spacing: .06em; color: var(--dim); margin: 18px 0 8px; }
aside h2:first-child { margin-top: 0; }
main { padding: 0 0 40px; }
.controls { position: sticky; top: 0; z-index: 5; background: var(--bg); border-bottom: 2px solid var(--edge); padding: 10px 18px; display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center; }
.chip { border: 1px solid var(--edge); border-radius: 999px; padding: 2px 10px; cursor: pointer; user-select: none; font-size: 12.5px; opacity: .45; }
.chip.on { opacity: 1; }
.chip .n { color: var(--dim); margin-left: 4px; }
input[type=search], select { background: var(--panel); color: var(--text); border: 1px solid var(--edge); border-radius: 6px; padding: 5px 8px; font: inherit; }
input[type=search] { width: 240px; }
label.toggle { color: var(--dim); cursor: pointer; user-select: none; }
label.toggle input { vertical-align: middle; }
.count { color: var(--dim); margin-left: auto; }
.sep { padding: 14px 18px 4px; color: var(--dim); font-weight: 600; letter-spacing: .04em; border-top: 1px solid var(--edge); margin-top: 6px; }
.sep.day { color: var(--event); font-size: 15px; border-top: 2px solid var(--edge); }
.row { display: grid; grid-template-columns: 92px 92px 130px 1fr; gap: 10px; padding: 3px 18px; border-left: 3px solid transparent; cursor: pointer; }
.row:hover { background: #ffffff08; }
.row.secret { border-left-color: var(--secret); background: #ff5a5a0d; }
.row.flash { background: #ffe0661f; }
.row .clock { color: var(--dim); font-variant-numeric: tabular-nums; }
.row .who { color: var(--dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.row .who a { color: inherit; text-decoration: none; border-bottom: 1px dotted var(--dim); }
.badge { display: inline-block; font-size: 11px; text-transform: uppercase; letter-spacing: .05em; border-radius: 4px; padding: 1px 6px; color: #16141c; font-weight: 700; }
.details { grid-column: 2 / -1; display: none; margin: 4px 0 6px; padding: 8px 10px; background: var(--panel); border: 1px solid var(--edge); border-radius: 6px; font-size: 12.5px; }
.row.open .details { display: block; }
.details table { border-collapse: collapse; }
.details td { padding: 1px 10px 1px 0; vertical-align: top; }
.details td:first-child { color: var(--dim); white-space: nowrap; }
.bar { display: inline-block; height: 9px; background: var(--decide); border-radius: 2px; vertical-align: middle; margin-right: 6px; }
.k-event { background: var(--event); } .k-perceive { background: var(--perceive); } .k-message { background: var(--message); }
.k-think { background: var(--think); } .k-person { background: var(--person); } .k-error { background: var(--error); }
.k-wake { background: var(--wake); } .k-tool { background: var(--tool); } .k-model { background: var(--model); }
.k-decide { background: var(--decide); } .k-memory { background: var(--memory); }
.t-think { color: var(--think); } .t-person { color: var(--person); } .t-error { color: var(--error); } .t-event { color: var(--event); }
.cast { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.cast td { padding: 3px 4px; border-bottom: 1px solid var(--edge); vertical-align: top; }
.cast tr { cursor: pointer; }
.cast tr:hover td { background: #ffffff08; }
.cast tr.sel td { background: #ba8cff22; }
.cast .m { color: var(--secret); font-weight: 700; }
.moment { display: block; padding: 4px 6px; border-radius: 4px; cursor: pointer; font-size: 12.5px; }
.moment:hover { background: #ffffff0d; }
.moment .c { color: var(--dim); margin-right: 6px; font-variant-numeric: tabular-nums; }
.moment.secret { color: var(--secret); }
.spoiler { filter: blur(5px); cursor: pointer; }
.spoiler.shown { filter: none; }
table.runs { width: 100%; border-collapse: collapse; }
table.runs th { text-align: left; color: var(--dim); font-weight: 600; padding: 8px 10px; border-bottom: 2px solid var(--edge); }
table.runs td { padding: 8px 10px; border-bottom: 1px solid var(--edge); }
table.runs tr:hover td { background: #ffffff08; }
.pill { border-radius: 999px; padding: 1px 9px; font-size: 12px; font-weight: 600; }
.pill.caught { background: #4caf7d33; color: #8fe0b2; } .pill.won { background: #ff5a5a33; color: #ff9a92; }
.pill.other { background: #ffffff14; color: var(--dim); }
.empty { padding: 30px 18px; color: var(--dim); }
"""

RUN_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>__TITLE__ · Millbrook log</title>
<style>__STYLE__</style></head>
<body>
<header>
  <h1 id="title"></h1>
  <div class="stats" id="stats"></div>
</header>
<div class="wrap">
  <aside>
    <h2>Key moments</h2>
    <div id="moments"></div>
    <h2>Cast <span style="text-transform:none;letter-spacing:0">(click to follow one person)</span></h2>
    <table class="cast" id="cast"></table>
  </aside>
  <main>
    <div class="controls">
      <span id="chips"></span>
      <input type="search" id="search" placeholder="Search text…  ( / )">
      <select id="who"><option value="">everyone</option></select>
      <select id="day"><option value="">all days</option></select>
      <label class="toggle"><input type="checkbox" id="moves"> comings &amp; goings</label>
      <label class="toggle"><input type="checkbox" id="secrets"> show secrets</label>
      <span class="count" id="count"></span>
    </div>
    <div id="timeline"></div>
  </main>
</div>
<script>
const META = __META__;
const ENTRIES = __ENTRIES__;
const KINDS = ["event","perceive","wake","think","message","tool","model","decide","person","memory","error"];
const DEFAULT_OFF = new Set(["perceive"]);
const HIDDEN_FIELDS = new Set(["time","turn","clock","kind","who","text","secret"]);
const SPOILER_FIELDS = new Set(["actual","secret_actual","murderer","target","motive","careful"]);
const NAME_FIELDS = ["to","overheard_by","overheard_clearly","person","about","victim","suspect","subject","match","reporter","source"];
const state = { kinds: new Set(KINDS.filter(k => !DEFAULT_OFF.has(k))), search: "", who: "", day: "", moves: false, secrets: false };
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

const isMove = e => e.kind === "event" && (e.cause === "routine" || e.cause === "plan expired" || String(e.cause||"").startsWith("plan:"));
const isSetup = e => e.cause === "setup";
const dayOf = e => (String(e.clock||"").match(/^Day (\d+)/) || [,""])[1];
const hourOf = e => (String(e.clock||"").match(/ (\d\d):/) || [,""])[1];
function involved(e) {
  const names = new Set([e.who]);
  for (const f of NAME_FIELDS) {
    const v = e[f];
    if (Array.isArray(v)) v.forEach(n => names.add(n)); else if (typeof v === "string") names.add(v);
  }
  return names;
}

// ---- header ------------------------------------------------------------------
document.getElementById("title").textContent = META.file.replace(".jsonl", "");
function renderStats() {
  const s = [
    ["seed", META.seed], ["residents", META.residents], ["from", META.start], ["to", META.end],
    ["turns", META.turns], ["entries", META.entries], ["whispers", META.whispers], ["kills", META.kills],
    ["outcome", META.outcome],
  ];
  if (META.model_calls) s.push(["model calls", META.model_calls], ["tokens", META.tokens], ["est. cost", "$" + META.cost]);
  if (state.secrets && META.murderer) s.push(["murderer", META.murderer + " — " + META.motive]);
  if (META.bad_lines) s.push(["unreadable lines", META.bad_lines]);
  document.getElementById("stats").innerHTML = s.map(([k, v]) => `<span>${esc(k)} <b>${esc(v ?? "–")}</b></span>`).join("");
}

// ---- cast ----------------------------------------------------------------------
const cast = ENTRIES.filter(e => isSetup(e) && e.person);
function renderCast() {
  document.getElementById("cast").innerHTML = cast.map(c => {
    const m = state.secrets && c.person === META.murderer;
    return `<tr data-name="${esc(c.person)}" class="${state.who === c.person ? "sel" : ""}">
      <td><b class="${m ? "m" : ""}">${esc(c.person)}</b>${m ? " 🔪" : ""}<br><span style="color:var(--dim)">${esc(c.trait)} ${esc(c.job)}</span></td>
      <td style="color:var(--dim)">${esc(c.look || "")}<br>${esc(c.home || "")}${c.workplace ? " · " + esc(c.workplace) : ""}</td></tr>`;
  }).join("");
  document.querySelectorAll("#cast tr").forEach(tr => tr.onclick = () => {
    state.who = state.who === tr.dataset.name ? "" : tr.dataset.name;
    document.getElementById("who").value = state.who;
    renderCast(); applyFilter();
  });
}
const whoSel = document.getElementById("who");
[...new Set(ENTRIES.map(e => e.who))].sort().forEach(n => whoSel.insertAdjacentHTML("beforeend", `<option>${esc(n)}</option>`));
const daySel = document.getElementById("day");
[...new Set(ENTRIES.map(dayOf).filter(Boolean))].forEach(d => daySel.insertAdjacentHTML("beforeend", `<option value="${d}">Day ${d}</option>`));

// ---- kind chips ----------------------------------------------------------------
const counts = {};
ENTRIES.forEach(e => counts[e.kind] = (counts[e.kind] || 0) + 1);
document.getElementById("chips").innerHTML = KINDS.filter(k => counts[k]).map(k =>
  `<span class="chip ${state.kinds.has(k) ? "on" : ""}" data-k="${k}"><span class="badge k-${k}">${k}</span><span class="n">${counts[k]}</span></span>`).join(" ");
document.querySelectorAll(".chip").forEach(ch => ch.onclick = () => {
  const k = ch.dataset.k;
  state.kinds.has(k) ? state.kinds.delete(k) : state.kinds.add(k);
  ch.classList.toggle("on"); applyFilter();
});

// ---- details ---------------------------------------------------------------------
function fieldValue(k, v) {
  if (k === "probabilities" && v && typeof v === "object") {
    return Object.entries(v).sort((a, b) => b[1] - a[1]).map(([o, p]) =>
      `<div><span class="bar" style="width:${Math.round(p * 160)}px"></span>${esc(o)} ${(p * 100).toFixed(1)}%</div>`).join("");
  }
  if (k === "accepted") return v ? "✅ accepted" : "❌ refused";
  if (Array.isArray(v) && v.every(x => typeof x !== "object")) return esc(v.join(", ")) || "—";
  if (v && typeof v === "object") return `<pre style="margin:0;white-space:pre-wrap">${esc(JSON.stringify(v, null, 1))}</pre>`;
  return esc(v);
}
function details(e) {
  const rows = Object.entries(e).filter(([k]) => !HIDDEN_FIELDS.has(k) && (state.secrets || !SPOILER_FIELDS.has(k)));
  rows.push(["real time", e.time], ["turn", e.turn]);
  return `<table>${rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${fieldValue(k, v)}</td></tr>`).join("")}</table>`;
}

// ---- timeline --------------------------------------------------------------------
const timeline = document.getElementById("timeline");
const rows = [];
let lastDay = null, lastHour = null;
ENTRIES.forEach((e, i) => {
  const d = dayOf(e), h = hourOf(e);
  if (d && d !== lastDay) {
    timeline.insertAdjacentHTML("beforeend", `<div class="sep day" data-day="${d}">Day ${d}</div>`);
    lastDay = d; lastHour = null;
  }
  if (h && h !== lastHour) {
    timeline.insertAdjacentHTML("beforeend", `<div class="sep hour" data-day="${d}" data-hour="${h}">${h}:00</div>`);
    lastHour = h;
  }
  const div = document.createElement("div");
  div.className = "row" + (e.secret ? " secret" : "");
  div.id = "e" + i;
  const textClass = ["think", "person", "error"].includes(e.kind) ? `t-${e.kind}` : (e.kind === "event" && e.who === "world" ? "t-event" : "");
  div.innerHTML = `<span class="clock">${esc(e.clock || "")}</span>
    <span><span class="badge k-${esc(e.kind)}">${esc(e.kind)}</span>${e.secret ? ' <span class="badge" style="background:var(--secret)">secret</span>' : ""}</span>
    <span class="who"><a href="#" data-name="${esc(e.who)}">${esc(e.who)}</a></span>
    <span class="${textClass}">${esc(e.text || "")}</span>
    <div class="details"></div>`;
  div.onclick = ev => {
    if (ev.target.dataset.name) { ev.preventDefault(); setWho(ev.target.dataset.name); return; }
    if (ev.target.closest(".details")) return;
    div.classList.toggle("open");
    if (div.classList.contains("open")) div.querySelector(".details").innerHTML = details(e);
  };
  timeline.appendChild(div);
  rows.push({ e, div, names: involved(e), hay: (e.text + " " + e.who).toLowerCase(), day: d });
});
const seps = [...timeline.querySelectorAll(".sep")];

function visible(r) {
  const e = r.e;
  if (!state.kinds.has(e.kind)) return false;
  if (e.secret && !state.secrets) return false;
  if (isSetup(e)) return false;
  if (!state.moves && isMove(e)) return false;
  if (state.day && r.day !== state.day) return false;
  if (state.who && !r.names.has(state.who)) return false;
  if (state.search && !r.hay.includes(state.search)) return false;
  return true;
}
function applyFilter() {
  let n = 0;
  const shownHours = new Set(), shownDays = new Set();
  rows.forEach(r => {
    const v = visible(r);
    r.div.style.display = v ? "" : "none";
    if (v) { n++; shownDays.add(r.day); shownHours.add(r.day + ":" + hourOf(r.e)); }
  });
  seps.forEach(s => {
    const show = s.dataset.hour ? shownHours.has(s.dataset.day + ":" + s.dataset.hour) : shownDays.has(s.dataset.day);
    s.style.display = show ? "" : "none";
  });
  document.getElementById("count").textContent = `${n} of ${rows.length} entries`;
  let empty = document.getElementById("empty");
  if (!n && !empty) timeline.insertAdjacentHTML("beforeend", '<div class="empty" id="empty">Nothing matches these filters.</div>');
  if (n && empty) empty.remove();
}
function setWho(name) {
  state.who = state.who === name ? "" : name;
  whoSel.value = state.who; renderCast(); applyFilter();
}

// ---- key moments -------------------------------------------------------------------
const MOMENT_CAUSES = new Set(["murder attempt", "theft", "arrest", "released", "truth revealed", "dna test", "report", "carelessness"]);
function isMoment(e) {
  return MOMENT_CAUSES.has(e.cause) || (e.kind === "person" && e.action === "whisper")
      || (e.kind === "perceive" && e.victim) || /run ends|begins with/.test(e.text || "")
      || (e.kind === "think" && e.who === "police") || e.kind === "error";
}
function renderMoments() {
  const html_ = ENTRIES.map((e, i) => [e, i]).filter(([e]) => isMoment(e) && (state.secrets || !e.secret)).map(([e, i]) =>
    `<span class="moment ${e.secret ? "secret" : ""}" data-i="${i}"><span class="c">${esc((e.clock || "").replace("Day ", "D"))}</span>${esc(e.text)}</span>`).join("");
  const box = document.getElementById("moments");
  box.innerHTML = html_ || '<span style="color:var(--dim)">None yet.</span>';
  box.querySelectorAll(".moment").forEach(m => m.onclick = () => {
    const r = rows[+m.dataset.i];
    if (r.div.style.display === "none") {   // make sure it can be seen
      state.kinds.add(r.e.kind); state.search = ""; state.who = ""; state.day = "";
      document.getElementById("search").value = ""; whoSel.value = ""; daySel.value = "";
      document.querySelector(`.chip[data-k="${r.e.kind}"]`)?.classList.add("on");
      renderCast(); applyFilter();
    }
    r.div.scrollIntoView({ block: "center" });
    r.div.classList.add("flash"); setTimeout(() => r.div.classList.remove("flash"), 1600);
  });
}

// ---- controls ------------------------------------------------------------------------
const search = document.getElementById("search");
search.oninput = () => { state.search = search.value.trim().toLowerCase(); applyFilter(); };
whoSel.onchange = () => { state.who = whoSel.value; renderCast(); applyFilter(); };
daySel.onchange = () => { state.day = daySel.value; applyFilter(); };
document.getElementById("moves").onchange = ev => { state.moves = ev.target.checked; applyFilter(); };
document.getElementById("secrets").onchange = ev => {
  state.secrets = ev.target.checked;
  renderStats(); renderCast(); renderMoments(); applyFilter();
  document.querySelectorAll(".row.open").forEach(d => d.classList.remove("open"));
};
document.addEventListener("keydown", ev => {
  if (ev.key === "/" && document.activeElement !== search) { ev.preventDefault(); search.focus(); }
  if (ev.key === "Escape") { search.value = ""; state.search = ""; applyFilter(); search.blur(); }
});
// settings can come from the URL, e.g. #who=Clara&secrets=1&search=knife&day=2&kinds=message,think
function fromHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.has("who")) state.who = h.get("who");
  if (h.has("search")) state.search = h.get("search").toLowerCase();
  if (h.has("day")) state.day = h.get("day");
  if (h.get("secrets") === "1") state.secrets = true;
  if (h.get("moves") === "1") state.moves = true;
  if (h.has("kinds")) state.kinds = new Set(h.get("kinds").split(","));
  whoSel.value = state.who; daySel.value = state.day; search.value = state.search;
  document.getElementById("secrets").checked = state.secrets;
  document.getElementById("moves").checked = state.moves;
  document.querySelectorAll(".chip").forEach(ch => ch.classList.toggle("on", state.kinds.has(ch.dataset.k)));
}
fromHash();
renderStats(); renderCast(); renderMoments(); applyFilter();
</script>
</body></html>
"""

INDEX_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Millbrook runs</title>
<style>__STYLE__</style></head>
<body>
<header><h1>Millbrook runs</h1><div class="stats">Newest first. Click a run to open its log. Murderers are blurred: click to reveal.</div></header>
<main style="padding:10px 22px">
<table class="runs" id="runs"></table>
</main>
<script>
const RUNS = __RUNS__;
const esc = s => String(s ?? "–").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function outcome(r) {
  const o = r.outcome || "";
  if (o.includes("murderer, was arrested")) return `<span class="pill caught">caught</span> <span style="color:var(--dim)">${esc(o)}</span>`;
  if (o.includes("killed")) return `<span class="pill won">murderer won</span> <span style="color:var(--dim)">${esc(o)}</span>`;
  return `<span class="pill other">${esc(o)}</span>`;
}
document.getElementById("runs").innerHTML =
  `<tr><th>run</th><th>seed</th><th>game time</th><th>entries</th><th>whispers</th><th>kills</th><th>outcome</th><th>murderer</th><th>model calls</th><th>est. cost</th></tr>` +
  RUNS.map(r => `<tr>
    <td><a href="${esc(r.page)}">${esc(r.file.replace(".jsonl", ""))}</a></td>
    <td>${esc(r.seed)}</td>
    <td>${esc(r.start)} → ${esc(r.end)}<br><span style="color:var(--dim)">${esc(r.turns)} turns</span></td>
    <td>${esc(r.entries)}</td><td>${esc(r.whispers)}</td><td>${esc(r.kills)}</td>
    <td>${outcome(r)}</td>
    <td>${r.murderer ? `<span class="spoiler" onclick="this.classList.toggle('shown')">${esc(r.murderer)}</span>` : "–"}</td>
    <td>${esc(r.model_calls)}</td><td>${r.cost ? "$" + esc(r.cost) : "–"}</td></tr>`).join("");
</script>
</body></html>
"""

if __name__ == "__main__":
    main()
