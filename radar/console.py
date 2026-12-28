"""Build a self-contained HTML dashboard.

The console displays ranked leads, sources, history, and reviewer feedback.
The local web server connects run controls to the command-line pipeline.
The dashboard renders tables and numeric evidence offline, with optional
chart enhancement from a CDN.
"""
import datetime, html, json, pathlib

import yaml

CDN_CHART = "https://cdn.jsdelivr.net/npm/chart.js@4.5.0/dist/chart.umd.js"

RED = "#b01513"
AMBER = "#c77b00"
GRAY = "#777"
TIER_COLOR = {"HOT": RED, "WATCH": AMBER, "MONITOR": GRAY}


# ----------------------------------------------------------------- data loading

def _load_json(path, default=None):
    p = pathlib.Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def gather(cfg, reports_dir="reports", data_dir="data"):
    """Pull everything the console needs off disk. Nothing is recomputed here."""
    rep = pathlib.Path(reports_dir)
    ledger = _load_json(pathlib.Path(data_dir) / "history.json",
                        {"markets": {}}) or {"markets": {}}

    runs = []
    for p in sorted(rep.glob("*-leads.json")):
        payload = _load_json(p)
        # Require the fields every view reads. A malformed or superseded file in
        # reports/ must not take the whole console down - one such file (a
        # duplicate left by a run-labelling bug, replaced with a pointer note) made
        # every tab fail to render.
        if not isinstance(payload, dict):
            continue
        if not payload.get("run_date") or not isinstance(payload.get("counts"), dict):
            continue
        payload.setdefault("ranked", [])
        payload.setdefault("open_items", [])
        payload.setdefault("levers", [])
        payload["_file"] = p.name
        runs.append(payload)
    runs.sort(key=lambda r: (r.get("run_date", ""), r.get("market", "")))

    registry = None
    reg_path = cfg.get("search_registry", "sources/registry.yaml")
    if pathlib.Path(reg_path).exists():
        registry = yaml.safe_load(pathlib.Path(reg_path).read_text(encoding="utf-8"))

    manifests = []
    for p in sorted(pathlib.Path(data_dir).glob("manifest-*.json")):
        m = _load_json(p)
        if m:
            manifests.append(m)

    feedback = _load_json(pathlib.Path(data_dir) / "feedback.json", []) or []

    return {"runs": runs, "ledger": ledger, "registry": registry,
            "manifests": manifests, "feedback": feedback}


# ------------------------------------------------------------------ transforms

def tier_series(ledger):
    """
    Every company's tier at every run, per market - the data behind page B4.

    This is the thing no single report could ever show: a company's trajectory.
    Northfield Panel flat at MONITOR across five runs with no outreach is a different
    story from a company that climbed WATCH to HOT in a fortnight, and until the
    ledger existed neither was visible.
    """
    out = []
    for market, book in (ledger.get("markets") or {}).items():
        for key, rec in (book.get("companies") or {}).items():
            tiers = rec.get("tiers") or []
            if not tiers:
                continue
            out.append({
                "market": market,
                "company": rec.get("display_name", key),
                "company_type": rec.get("company_type", "unknown"),
                "first_seen": rec.get("first_seen"),
                "last_seen": rec.get("last_seen"),
                "appearances": len(rec.get("appearances") or []),
                "outreach": len(rec.get("outreach") or []),
                "points": [{"run": t.get("run"), "tier": t.get("tier"),
                            "score": t.get("score"),
                            "display": t.get("display_score"),
                            "novelty": t.get("novelty"),
                            "comparable": t.get("fit_known", True)}
                           for t in tiers],
            })
    out.sort(key=lambda r: (-r["appearances"], r["company"]))
    return out


def source_rows(registry):
    if not registry:
        return []
    rows = []
    for s in registry.get("sources", []):
        y = s.get("yield") or {}
        runs = int(y.get("runs") or 0)
        sigs = int(y.get("signals") or 0)
        rows.append({
            "id": s["id"], "name": s["name"], "url": s.get("url", ""),
            "domain": s.get("domain", ""),
            "countries": ", ".join(s.get("countries") or []),
            "regions": ", ".join(s.get("regions") or []) or "national",
            "industries": ", ".join(s.get("industries") or []),
            "category": s.get("category", ""),
            "access": s.get("access", ""), "status": s.get("status", ""),
            "tier": s.get("tier", ""), "rank": s.get("rank", 50),
            "runs": runs, "signals": sigs,
            "rate": round(sigs / runs, 2) if runs else None,
            "dry": int(y.get("dry_streak") or 0),
            "last_signal": y.get("last_signal"),
            "rank_why": s.get("rank_why") or s.get("notes") or "",
            "queries": len(s.get("queries") or []),
        })
    rows.sort(key=lambda r: (r["status"] != "approved", r["rank"], r["id"]))
    return rows


# ----------------------------------------------------------------------- render

def build(cfg, out_path="reports/console.html", reports_dir="reports",
          data_dir="data", served=False):
    """
    Write the console.

    `served` tells the page an API is behind it. Opened as a plain file it is
    read-only and the Run page says so plainly, with the command to copy; served
    by `run.py --serve` the Run page can actually start a scan. Same file either
    way, so there is nothing to keep in sync.
    """
    d = gather(cfg, reports_dir, data_dir)
    payload = {
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "runs": d["runs"],
        "history": tier_series(d["ledger"]),
        "sources": source_rows(d["registry"]),
        "manifests": d["manifests"],
        "feedback": d["feedback"],
        "registry_version": (d["registry"] or {}).get("version"),
    }

    from . import feedback as fb_mod
    fb_metrics = fb_mod.metrics(pathlib.Path(data_dir) / "feedback.json")
    payload["feedback_metrics"] = fb_metrics
    payload["served"] = bool(served)

    doc = _TEMPLATE.replace("__DATA__", json.dumps(payload, ensure_ascii=False,
                                                   default=str))
    doc = doc.replace("__CDN_CHART__", CDN_CHART)
    doc = doc.replace("__GENERATED__", html.escape(payload["generated"]))

    p = pathlib.Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(doc, encoding="utf-8")
    return p


_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Signal Radar Console</title>
<script src="__CDN_CHART__"></script>
<style>
:root{--red:#b01513;--amber:#c77b00;--gray:#777;--ink:#222;--line:#e4e4e7;--bg:#fafafa}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:0;color:var(--ink);background:#fff}
header{background:var(--red);color:#fff;padding:14px 22px}
header h1{margin:0;font-size:19px;letter-spacing:.3px}
header .sub{opacity:.85;font-size:12px;margin-top:3px}
nav{display:flex;gap:2px;background:var(--bg);border-bottom:1px solid var(--line);padding:0 14px;flex-wrap:wrap}
nav button{background:none;border:0;padding:11px 16px;font-size:13.5px;cursor:pointer;color:#555;
 border-bottom:2px solid transparent;font-family:inherit}
nav button:hover{color:var(--red)}
nav button.on{color:var(--red);font-weight:600;border-bottom-color:var(--red)}
main{padding:20px 22px 60px;max-width:1440px}
section{display:none}section.on{display:block}
h2{font-size:16px;color:var(--red);margin:26px 0 8px}
h2:first-child{margin-top:0}
p.note{color:#666;font-size:12.5px;margin:6px 0 14px;max-width:960px;line-height:1.5}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin:8px 0 18px}
.card{border:1px solid var(--line);border-radius:7px;padding:12px 16px;min-width:130px;background:var(--bg)}
.card .n{font-size:26px;font-weight:600;line-height:1.1}
.card .l{font-size:11px;color:#666;text-transform:uppercase;letter-spacing:.5px;margin-top:3px}
.card .h{font-size:11px;color:#888;margin-top:5px}
table{border-collapse:collapse;width:100%;font-size:12.5px}
th{background:var(--red);color:#fff;text-align:left;padding:7px 9px;position:sticky;top:0;font-weight:600}
td{border-bottom:1px solid var(--line);padding:6px 9px;vertical-align:top}
tr:hover td{background:#fdf7f6}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.tier{font-weight:700;font-size:11px}
.pill{display:inline-block;font-size:10px;font-weight:700;padding:1px 6px;border-radius:3px;color:#fff}
.pill.NEW{background:var(--red)}.pill.UPDATED{background:var(--amber)}
.pill.OPEN{background:var(--gray)}
.pill.approved{background:#2c7a4b}.pill.candidate{background:var(--amber)}
.pill.retired,.pill.rejected{background:#999}
.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 14px}
.bar label{font-size:12px;color:#555}
select,input[type=search]{font-family:inherit;font-size:12.5px;padding:5px 7px;border:1px solid var(--line);
 border-radius:5px;background:#fff}
.chart{border:1px solid var(--line);border-radius:7px;margin:10px 0 20px;min-height:60px}
.wrap{max-height:620px;overflow:auto;border:1px solid var(--line);border-radius:7px}
.empty{color:#888;font-size:13px;padding:22px;border:1px dashed var(--line);border-radius:7px;background:var(--bg)}
a{color:#0563c1}
code{background:#f3f3f5;padding:1px 4px;border-radius:3px;font-size:11.5px}
.spark{font-family:ui-monospace,monospace;letter-spacing:1px}
footer{color:#888;font-size:11.5px;padding:0 22px 30px;max-width:1000px;line-height:1.6}
fieldset{border:1px solid var(--line);border-radius:7px;padding:12px 16px;margin:0 0 14px;min-width:0}
legend{font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:#666;padding:0 6px}
.opts{display:flex;gap:8px;flex-wrap:wrap}
.opt{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);border-radius:6px;
 padding:6px 11px;font-size:12.5px;cursor:pointer;background:#fff;user-select:none}
.opt:hover{border-color:var(--red)}
.opt.sel{border-color:var(--red);background:#fdf0ef;font-weight:600}
.opt input{margin:0;accent-color:var(--red)}
.opt .sm{color:#999;font-size:10.5px;font-weight:400}
.opt.off{opacity:.5;cursor:not-allowed}
button.go{background:var(--red);color:#fff;border:0;border-radius:6px;padding:10px 20px;
 font-size:13.5px;font-weight:600;cursor:pointer;font-family:inherit}
button.go:hover{background:#8f1110}
button.go:disabled{background:#bbb;cursor:not-allowed}
button.alt{background:#fff;color:var(--ink);border:1px solid var(--line);border-radius:6px;
 padding:10px 16px;font-size:13.5px;cursor:pointer;font-family:inherit}
button.alt:hover{border-color:var(--red);color:var(--red)}
pre.log{background:#1d1d20;color:#e6e6e6;padding:13px 15px;border-radius:7px;font-size:11.5px;
 line-height:1.55;max-height:400px;overflow:auto;white-space:pre-wrap;word-break:break-word;margin:10px 0}
pre.log .ok{color:#7fd67f}pre.log .err{color:#ff8b8b}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:900px){.grid2{grid-template-columns:1fr}}
.banner{border-left:3px solid var(--amber);background:#fffaf0;padding:11px 15px;border-radius:0 6px 6px 0;
 font-size:12.5px;line-height:1.55;margin:0 0 16px}
.banner b{color:#8a5a00}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
.dot.run{background:var(--amber);animation:pulse 1.1s infinite}
.dot.done{background:#2c7a4b}.dot.fail{background:var(--red)}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.25}}
</style></head><body>
<header>
  <h1>Signal Radar &mdash; console</h1>
  <div class="sub">Prototype. Every signal must be verified before outreach. Built __GENERATED__</div>
</header>
<nav>
  <button data-t="run" class="on">Run</button>
  <button data-t="report">Report</button>
  <button data-t="history">History</button>
  <button data-t="sources">Sources</button>
  <button data-t="feedback">Feedback</button>
  <button data-t="runs">Run log</button>
</nav>
<main>
  <section id="run" class="on"></section>
  <section id="report"></section>
  <section id="history"></section>
  <section id="sources"></section>
  <section id="feedback"></section>
  <section id="runs"></section>
</main>
<footer>
  Self-contained: no server, no database, no hosting cost. Charts need the Chart.js
  CDN; with no network every table and number still renders.
</footer>
<script>
const D = __DATA__;
const esc = s => String(s==null?"":s).replace(/[&<>"]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const TC = {HOT:"#b01513", WATCH:"#c77b00", MONITOR:"#777"};
const has = window.Chart !== undefined;

document.querySelectorAll("nav button").forEach(b=>b.onclick=()=>{
  document.querySelectorAll("nav button").forEach(x=>x.classList.remove("on"));
  document.querySelectorAll("section").forEach(x=>x.classList.remove("on"));
  b.classList.add("on");
  document.getElementById(b.dataset.t).classList.add("on");
});

function card(n,l,h,color){
  return `<div class="card"><div class="n" ${color?`style="color:${color}"`:""}>${n}</div>
          <div class="l">${esc(l)}</div>${h?`<div class="h">${esc(h)}</div>`:""}</div>`;
}
const CHARTS = {};
/* One entry point for every chart. Destroys any existing instance on the same
   canvas first: without that, redrawing on a filter change leaks Chart.js
   instances and the old chart's tooltips keep firing over the new one. */
function chart(id, cfg, height){
  const host = document.getElementById(id);
  if(!host) return;
  if(!has){ host.innerHTML =
    '<div class="empty">Charts need the Chart.js CDN. Every table and number below is unaffected.</div>';
    return; }
  if(CHARTS[id]){ CHARTS[id].destroy(); delete CHARTS[id]; }
  host.innerHTML = '<canvas style="max-height:' + (height||300) + 'px"></canvas>';
  cfg.options = Object.assign({responsive:true, maintainAspectRatio:false,
    animation:false, plugins:{legend:{display:false}}}, cfg.options||{});
  CHARTS[id] = new Chart(host.querySelector("canvas"), cfg);
}
const trunc = (s,n) => String(s).length>n ? String(s).slice(0,n-1)+"\u2026" : String(s);


/* ------------------------------------------------------------------ REPORT */
function renderReport(){
  const el = document.getElementById("report");
  if(!D.runs.length){ el.innerHTML='<div class="empty">No runs yet. Run <code>python3 run.py</code>.</div>'; return; }
  const markets=[...new Set(D.runs.map(r=>r.market))];
  el.innerHTML = `
    <div class="bar">
      <label>Run</label><select id="rSel"></select>
      <label>Tier</label><select id="rTier"><option value="">all</option>
        <option>HOT</option><option>WATCH</option><option>MONITOR</option></select>
      <label>Status</label><select id="rNov"><option value="">all</option>
        <option>NEW</option><option>UPDATED</option><option>OPEN</option></select>
      <input type="search" id="rQ" placeholder="filter company or signal...">
    </div>
    <div id="rCards" class="cards"></div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px">
      <div><h2>Score by company</h2><div id="rBar" class="chart"></div></div>
      <div><h2>Signals by type</h2><div id="rPie" class="chart"></div></div>
    </div>
    <h2 id="rHead">Companies</h2>
    <p class="note" id="rNote"></p>
    <div class="wrap"><table id="rTbl"></table></div>
    <h2>Market levers</h2>
    <p class="note">Items affecting every prospect rather than one company. They score
      low by design and are reported here rather than ranked.</p>
    <div id="rLev"></div>`;

  const sel=document.getElementById("rSel");
  D.runs.slice().reverse().forEach((r,i)=>{
    const o=document.createElement("option");
    o.value=D.runs.length-1-i;
    o.textContent=`${r.run_date}  ${r.market}  (${r.counts.ranked} ranked, ${r.counts.open} held)`;
    sel.appendChild(o);
  });
  const draw=()=>{
    // Fall back to the newest run if the select value is stale or out of range -
    // otherwise a reload with a changed run list throws before anything renders.
    const r=D.runs[+sel.value] || D.runs[D.runs.length-1];
    if(!r) return;
    const tf=document.getElementById("rTier").value;
    const nf=document.getElementById("rNov").value;
    const q=document.getElementById("rQ").value.toLowerCase();
    const all=[...r.ranked.map(x=>({...x,_n:x.novelty||"NEW"})),
               ...r.open_items.map(x=>({...x,_n:"OPEN"}))];
    const rows=all.filter(x=>(!tf||x.tier===tf)&&(!nf||x._n===nf)&&
      (!q||x.company.toLowerCase().includes(q)||
        (x.signals||[]).some(s=>(s.signal_type||"").toLowerCase().includes(q)||
                                (s.summary||"").toLowerCase().includes(q))));

    document.getElementById("rCards").innerHTML =
      card(r.counts.ranked,"in ranking","what changed this week")+
      card(r.counts.new,"new",null,TC.HOT)+
      card(r.counts.updated,"updated",null,TC.WATCH)+
      card(r.counts.open,"previously reported","nothing new since",TC.MONITOR)+
      card(r.counts.signals,"signals")+
      card(r.counts.levers,"market levers");

    const bar=r.ranked.slice().sort((a,b)=>(b.display_score??b.score)-(a.display_score??a.score));
    chart("rBar",{type:"bar",
      data:{labels:bar.map(x=>trunc(x.company,34)),
        datasets:[{data:bar.map(x=>x.display_score??x.score),
          backgroundColor:bar.map(x=>TC[x.tier]),borderWidth:0}]},
      options:{indexAxis:"y",
        scales:{x:{title:{display:true,
                    text:r.ranked[0]&&r.ranked[0].display_score!=null?"score /100":"points"},
                   grid:{color:"#eee"}},
                y:{grid:{display:false},ticks:{font:{size:10}}}},
        plugins:{tooltip:{callbacks:{
          title:it=>bar[it[0].dataIndex].company,
          label:it=>{const b=bar[it.dataIndex];
            return b.tier+" \u00b7 "+it.formattedValue+" \u00b7 "+(b.novelty||"NEW");}}}}}
    }, Math.max(200, 30*bar.length+70));

    const cnt={};
    all.forEach(x=>(x.signals||[]).forEach(s=>cnt[s.signal_type]=(cnt[s.signal_type]||0)+1));
    (r.levers||[]).forEach(x=>(x.signals||[]).forEach(s=>cnt[s.signal_type]=(cnt[s.signal_type]||0)+1));
    const ks=Object.keys(cnt).sort((a,b)=>cnt[b]-cnt[a]);
    chart("rPie",{type:"doughnut",
      data:{labels:ks.map(k=>k+" ("+cnt[k]+")"),
        datasets:[{data:ks.map(k=>cnt[k]),
          backgroundColor:["#b01513","#c77b00","#2c7a4b","#3b6ea5","#7a4b8f","#999",
                           "#c96","#69a","#a96","#5a7"],
          borderWidth:1,borderColor:"#fff"}]},
      options:{cutout:"45%",plugins:{legend:{display:true,position:"right",
        labels:{font:{size:10},boxWidth:11,padding:7}}}}}, 330);

    document.getElementById("rHead").textContent=`Companies (${rows.length} of ${all.length})`;
    document.getElementById("rNote").textContent =
      `${r.headline||""}  Rows marked OPEN are held out of the ranking because nothing has changed since they were last reported.`;
    document.getElementById("rTbl").innerHTML =
      `<tr><th>Tier</th><th>Company</th><th class="num">Score</th><th>Status</th>
       <th>Signals &amp; next step</th></tr>` +
      (rows.length?rows.map(x=>`<tr>
        <td class="tier" style="color:${TC[x.tier]}">${esc(x.tier)}</td>
        <td><b>${esc(x.company)}</b>${x.company_type&&x.company_type!=="unknown"
            ?`<br><span style="color:#888;font-size:11px">${esc(x.company_type)}</span>`:""}</td>
        <td class="num">${x.display_score!=null?x.display_score+"/100":x.score}</td>
        <td><span class="pill ${x._n}">${x._n}</span>${x.status_line
            ?`<br><span style="color:#888;font-size:11px">${esc(x.status_line)}</span>`
            :(x._n==="UPDATED"?`<br><span style="color:#888;font-size:11px">${x.times_seen}× since ${esc(x.first_seen)}</span>`:"")}</td>
        <td>${(x.signals||[]).map(s=>{
          const isNew=(x.new_signals||[]).some(n=>n.url===s.url);
          return `${isNew?'<span class="pill NEW">NEW</span> ':""}<b>${esc(s.signal_type)}</b>
            <span style="color:#999">(${esc(s.region)}, ${esc(s.date)})</span> ${esc(s.summary)}
            ${s.url?`<a href="${esc(s.url)}" target="_blank" rel="noopener">src</a>`:""}
            ${s.action?`<br><i style="color:${TC.HOT}">${esc(s.action)}</i>`:""}`;
        }).join("<br>")}</td></tr>`).join("")
        :`<tr><td colspan="5" style="color:#888;padding:16px">Nothing matches that filter.</td></tr>`);

    document.getElementById("rLev").innerHTML = (r.levers||[]).length
      ? `<div class="wrap"><table><tr><th>Item</th><th>Date</th><th>What it is</th></tr>`+
        r.levers.map(l=>(l.signals||[]).map(s=>`<tr><td><b>${esc(l.company)}</b></td>
          <td>${esc(s.date)}</td><td>${esc(s.summary)}
          ${s.url?`<a href="${esc(s.url)}" target="_blank" rel="noopener">src</a>`:""}</td></tr>`).join("")).join("")+
        `</table></div>`
      : '<div class="empty">No market levers in this run.</div>';
  };
  ["rSel","rTier","rNov"].forEach(i=>document.getElementById(i).onchange=draw);
  document.getElementById("rQ").oninput=draw;
  draw();
}

/* ----------------------------------------------------------------- HISTORY */
function renderHistory(){
  const el=document.getElementById("history");
  if(!D.history.length){ el.innerHTML='<div class="empty">Ledger is empty. Build it with <code>python3 backfill_history.py --reset</code>.</div>'; return; }
  const markets=[...new Set(D.history.map(h=>h.market))].sort();
  el.innerHTML=`
    <h2>Tier history</h2>
    <p class="note">What no single weekly report can show: a company's trajectory.
      A flat MONITOR line across five runs with no outreach is a different story
      from a climb to HOT in a fortnight. Gaps mean the company was not found that
      week. Dotted segments span a scoring-model change, so the two ends are not
      strictly comparable &mdash; Canadian runs before 2026-09-23 carry no company
      type and were scored with the 0.70 "unknown" multiplier.</p>
    <div class="bar">
      <label>Market</label><select id="hM">${markets.map(m=>`<option>${m}</option>`).join("")}</select>
      <label>From</label><input type="date" id="hFrom">
      <label>to</label><input type="date" id="hTo">
      <label>Min appearances</label><select id="hMin">
        <option value="1">1</option><option value="2" selected>2</option>
        <option value="3">3</option></select>
    </div>
    <div id="hCards" class="cards"></div>
    <div id="hChart" class="chart"></div>
    <h2>Companies on file</h2>
    <div class="wrap"><table id="hTbl"></table></div>`;

  const allRuns=[...new Set(D.history.flatMap(h=>h.points.map(p=>p.run)))].sort();
  document.getElementById("hFrom").value=allRuns[0]||"";
  document.getElementById("hTo").value=allRuns[allRuns.length-1]||"";
  const RANK={MONITOR:1,WATCH:2,HOT:3};

  const draw=()=>{
    const m=document.getElementById("hM").value;
    const f=document.getElementById("hFrom").value, t=document.getElementById("hTo").value;
    const min=+document.getElementById("hMin").value;
    const rows=D.history.filter(h=>h.market===m)
      .map(h=>({...h,points:h.points.filter(p=>(!f||p.run>=f)&&(!t||p.run<=t))}))
      .filter(h=>h.points.length>=min);

    const runsIn=allRuns.filter(rr=>(!f||rr>=f)&&(!t||rr<=t));
    const PAL2=["#b01513","#c77b00","#2c7a4b","#3b6ea5","#7a4b8f","#c96","#69a","#a96",
                "#5a7","#95a","#a55","#578","#875","#7a5","#a78","#559"];
    const stale=rows.filter(h=>h.points.length>=2&&h.outreach===0);
    document.getElementById("hCards").innerHTML=
      card(rows.length,"companies",`${min}+ appearances in range`)+
      card(stale.length,"repeatedly reported","never contacted",TC.HOT)+
      card(rows.filter(h=>h.outreach>0).length,"contacted","per sales feedback","#2c7a4b")+
      card(allRuns.filter(r=>(!f||r>=f)&&(!t||r<=t)).length,"runs in range");

    chart("hChart",{type:"line",
      data:{labels:runsIn,
        datasets:rows.slice(0,16).map((h,i)=>({
          label:trunc(h.company,26),
          // null where the company was not found that week, so the line BREAKS
          // rather than implying it was still being reported
          data:runsIn.map(rr=>{const pt=h.points.find(x=>x.run===rr);
                               return pt?(RANK[pt.tier]||1):null;}),
          borderColor:PAL2[i%PAL2.length], backgroundColor:PAL2[i%PAL2.length],
          borderWidth:2, tension:0, spanGaps:false,
          // dotted where the series crosses a scoring-model change, so nobody
          // reads an artefact of the company_fit rollout as a real tier move
          borderDash:h.points.some(pt=>!pt.comparable)?[5,4]:[],
          pointRadius:4, pointHoverRadius:6,
          pointBackgroundColor:runsIn.map(rr=>{const pt=h.points.find(x=>x.run===rr);
                               return pt?TC[pt.tier]:"rgba(0,0,0,0)";})
        }))},
      options:{
        scales:{y:{min:.6,max:3.4,grid:{color:"#eee"},
                   ticks:{stepSize:1,
                     callback:v=>({1:"MONITOR",2:"WATCH",3:"HOT"}[v]||"")}},
                x:{grid:{display:false}}},
        plugins:{legend:{display:true,position:"bottom",
                   labels:{font:{size:10},boxWidth:11,padding:6}},
                 tooltip:{callbacks:{label:it=>{
                   const h=rows.slice(0,16)[it.datasetIndex];
                   const pt=h.points.find(x=>x.run===it.label);
                   if(!pt) return "";
                   return h.company+": "+pt.tier+" \u00b7 "+pt.score+" pts \u00b7 "+
                          (pt.novelty||"")+(pt.comparable?"":" (not comparable)");}}}}}
    }, Math.min(560, Math.max(300, 24*Math.min(rows.length,16)+150)));

    document.getElementById("hTbl").innerHTML=
      `<tr><th>Company</th><th>Type</th><th class="num">Times</th><th>First</th><th>Last</th>
       <th>Path</th><th>Outreach</th></tr>`+
      rows.map(h=>{
        const path=h.points.map(p=>p.tier[0]).join("");
        const last=h.points[h.points.length-1]||{};
        return `<tr><td><b>${esc(h.company)}</b></td>
          <td style="color:#888">${esc(h.company_type)}</td>
          <td class="num">${h.points.length}</td>
          <td>${esc(h.first_seen)}</td><td>${esc(h.last_seen)}</td>
          <td class="spark" title="H=HOT W=WATCH M=MONITOR"
              style="color:${TC[last.tier]||"#777"}">${esc(path)}</td>
          <td>${h.outreach?`<span style="color:#2c7a4b">${h.outreach} logged</span>`
               :'<span style="color:#b01513">none recorded</span>'}</td></tr>`;
      }).join("");
  };
  ["hM","hFrom","hTo","hMin"].forEach(i=>document.getElementById(i).onchange=draw);
  draw();
}

/* ----------------------------------------------------------------- SOURCES */
function renderSources(){
  const el=document.getElementById("sources");
  if(!D.sources.length){ el.innerHTML='<div class="empty">No registry found. Build it with <code>python3 migrate_registry.py --write</code>.</div>'; return; }
  const S=D.sources;
  const cats=[...new Set(S.map(s=>s.category))].sort();
  el.innerHTML=`
    <h2>Source database <span style="color:#888;font-weight:400;font-size:13px">
      registry v${esc(D.registry_version)}</span></h2>
    <p class="note">Read-only here. Weekly runs query <b>approved</b> sources only;
      discovery writes finds as <b>candidate</b> and they stay inert until approved,
      which is what keeps the two-person sign-off commitment real. Approve with
      <code>python3 run.py --review-sources</code>. Rotation: tier A every run,
      B alternate weeks, C monthly.</p>
    <div id="sCards" class="cards"></div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px">
      <div><h2>By category</h2><div id="sCat" class="chart"></div></div>
      <div><h2>By access method</h2><div id="sAcc" class="chart"></div></div>
    </div>
    <div class="bar">
      <label>Status</label><select id="sSt"><option value="">all</option>
        ${[...new Set(S.map(s=>s.status))].map(x=>`<option>${x}</option>`).join("")}</select>
      <label>Country</label><select id="sC"><option value="">all</option>
        <option>CA</option><option>US</option></select>
      <label>Category</label><select id="sCg"><option value="">all</option>
        ${cats.map(c=>`<option>${c}</option>`).join("")}</select>
      <input type="search" id="sQ" placeholder="filter name or domain...">
    </div>
    <div class="wrap"><table id="sTbl"></table></div>`;

  const byCat={},byAcc={};
  S.forEach(s=>{byCat[s.category]=(byCat[s.category]||0)+1;
                byAcc[s.access]=(byAcc[s.access]||0)+1;});
  const ck=Object.keys(byCat).sort((a,b)=>byCat[b]-byCat[a]);
  chart("sCat",{type:"bar",
    data:{labels:ck.map(k=>k.replace(/_/g," ")),
      datasets:[{data:ck.map(k=>byCat[k]),backgroundColor:"#b01513",borderWidth:0}]},
    options:{indexAxis:"y",
      scales:{x:{grid:{color:"#eee"},ticks:{precision:0}},
              y:{grid:{display:false},ticks:{font:{size:10}}}}}},
    Math.max(240, 24*ck.length+60));
  const ak=["fetch","api","search"].filter(k=>byAcc[k]);
  chart("sAcc",{type:"bar",
    data:{labels:ak,datasets:[{data:ak.map(k=>byAcc[k]),
      backgroundColor:["#2c7a4b","#3b6ea5","#c77b00"],borderWidth:0}]},
    options:{scales:{y:{grid:{color:"#eee"},ticks:{precision:0}},
      x:{grid:{display:false},title:{display:true,
         text:"fetch and api are deterministic; search is not"}}}}}, 240);

  const draw=()=>{
    const st=document.getElementById("sSt").value, c=document.getElementById("sC").value,
          cg=document.getElementById("sCg").value, q=document.getElementById("sQ").value.toLowerCase();
    const rows=S.filter(s=>(!st||s.status===st)&&(!c||s.countries.includes(c))&&
      (!cg||s.category===cg)&&(!q||s.name.toLowerCase().includes(q)||s.domain.includes(q)));
    document.getElementById("sCards").innerHTML=
      card(S.filter(s=>s.status==="approved").length,"approved","queried in runs","#2c7a4b")+
      card(S.filter(s=>s.status==="candidate").length,"candidates","awaiting your approval",TC.WATCH)+
      card(S.filter(s=>s.signals>0).length,"producing","have yielded signals")+
      card(S.filter(s=>s.runs===0&&s.status==="approved").length,"never queried","below the budget cut")+
      card(S.filter(s=>s.status==="retired").length,"retired","12 dry runs");
    document.getElementById("sTbl").innerHTML=
      `<tr><th>Source</th><th>Status</th><th>Cat</th><th>Cover</th><th>Acc</th><th>T</th>
       <th class="num">Rank</th><th class="num">Sigs</th><th class="num">Runs</th><th>Why that rank</th></tr>`+
      rows.map(s=>`<tr>
        <td><b>${s.url?`<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>`:esc(s.name)}</b>
            <br><span style="color:#999;font-size:11px">${esc(s.domain)}</span></td>
        <td><span class="pill ${s.status}">${esc(s.status)}</span></td>
        <td style="font-size:11px;color:#666">${esc(s.category.replace(/_/g," "))}</td>
        <td style="font-size:11px">${esc(s.countries)}<br><span style="color:#999">${esc(s.regions)}</span></td>
        <td style="font-size:11px">${esc(s.access)}</td><td>${esc(s.tier)}</td>
        <td class="num">${s.rank}</td>
        <td class="num" ${s.signals?'style="color:#2c7a4b;font-weight:600"':""}>${s.signals}</td>
        <td class="num" style="color:#888">${s.runs}</td>
        <td style="font-size:11px;color:#666;max-width:330px">${esc(s.rank_why)}</td></tr>`).join("");
  };
  ["sSt","sC","sCg"].forEach(i=>document.getElementById(i).onchange=draw);
  document.getElementById("sQ").oninput=draw;
  draw();
}

/* ---------------------------------------------------------------- FEEDBACK */
function renderFeedback(){
  const el=document.getElementById("feedback"), m=D.feedback_metrics;
  if(!m){ el.innerHTML=`<div class="empty">No sales feedback yet.<br><br>
    Send the table generated with each run
    (<code>reports/&lt;date&gt;-feedback.md</code>), then load the reply with
    <code>python3 run.py --ingest-feedback reply.csv</code>.<br><br>
    The first column &mdash; "did you already know about this company?" &mdash; is
    the number January turns on.</div>`; return; }
  const pct=(v,n)=>v==null?'<span style="color:#888">not answered</span>':`${v}%`;
  el.innerHTML=`
    <h2>Sales feedback</h2>
    <p class="note"><b>${esc(m.caveat)}</b></p>
    <div class="cards">
      ${card(pct(m.new_lead_rate_pct),"new to sales",`n=${m.new_lead_n} · the January number`,TC.HOT)}
      ${card(pct(m.precision_pct),"real prospect",`n=${m.precision_n}`)}
      ${card(pct(m.contact_rate_pct),"contacted",`n=${m.contact_n}`)}
      ${card(pct(m.contact_to_conversation_pct),"to conversation+",`of ${m.contacted_total} contacted`)}
      ${card(m.responses,"rows returned")}
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px">
      <div><h2>Where contacts got to</h2><div id="fSt" class="chart"></div></div>
      <div><h2>Notes from sales</h2><div class="wrap" style="max-height:340px">
        <table><tr><th>Company</th><th>Knew</th><th>Relevant</th><th>Stage</th><th>Note</th></tr>
        ${D.feedback.filter(f=>f.note||f.stage).map(f=>`<tr>
          <td>${esc(f.company)}</td>
          <td>${f.knew===null?"-":(f.knew?"yes":'<b style="color:#2c7a4b">no</b>')}</td>
          <td>${f.relevant===null?"-":(f.relevant?"yes":'<b style="color:#b01513">no</b>')}</td>
          <td>${esc(f.stage||"-")}</td><td style="max-width:400px">${esc(f.note||"")}</td>
        </tr>`).join("")}</table></div></div>
    </div>`;
  const ks=Object.keys(m.stages||{});
  if(ks.length) chart("fSt",{type:"bar",
    data:{labels:ks,datasets:[{data:ks.map(k=>m.stages[k]),
      backgroundColor:ks.map(k=>k==="order"?"#2c7a4b":k==="not interested"?"#999":"#b01513"),
      borderWidth:0}]},
    options:{scales:{y:{grid:{color:"#eee"},ticks:{precision:0}},
                     x:{grid:{display:false}}}}}, 300);
  else document.getElementById("fSt").innerHTML='<div class="empty">No stages recorded yet.</div>';
}

/* -------------------------------------------------------------------- RUNS */
function renderRuns(){
  const el=document.getElementById("runs");
  el.innerHTML=`
    <h2>Run log</h2>
    <p class="note">One row per run. The manifest records the registry fingerprint,
      every source queried and every query string &mdash; the artefact that makes
      "we read an approved list of sources" demonstrable rather than asserted.
      A fingerprint change between two runs means the source list changed, which is
      the first thing worth knowing when two runs disagree.</p>
    <div class="wrap"><table>
      <tr><th>Date</th><th>Market</th><th class="num">Ranked</th><th class="num">New</th>
      <th class="num">Upd</th><th class="num">Held</th><th class="num">Signals</th></tr>
      ${D.runs.slice().reverse().map(r=>`<tr><td>${esc(r.run_date)}</td><td>${esc(r.market)}</td>
        <td class="num">${r.counts.ranked}</td><td class="num">${r.counts.new}</td>
        <td class="num">${r.counts.updated}</td>
        <td class="num" style="color:#888">${r.counts.open}</td>
        <td class="num">${r.counts.signals}</td></tr>`).join("")}
    </table></div>
    <h2>Search manifests</h2>
    ${D.manifests.length?`<div class="wrap"><table>
      <tr><th>Date</th><th>Market</th><th>Fingerprint</th><th>Tiers</th>
      <th class="num">Sources</th><th class="num">Queries</th><th class="num">Signals</th></tr>
      ${D.manifests.slice().reverse().map(m=>`<tr><td>${esc(m.run_date)}</td>
        <td>${esc(m.market)}</td><td><code>${esc(m.registry_fingerprint)}</code></td>
        <td>${esc((m.active_tiers||[]).join(","))}</td>
        <td class="num">${(m.sources_queried||[]).length}</td>
        <td class="num">${(m.queries||[]).length}</td>
        <td class="num">${m.signals_collected==null?"-":m.signals_collected}</td></tr>`).join("")}
    </table></div>`
    :`<div class="empty">No manifests yet. These are written by live runs
      (<code>python3 run.py</code>); re-scoring saved signals with
      <code>--offline</code> does not produce one, because no search happened.</div>`}`;
}

/* -------------------------------------------------------------------- RUN (B1) */
/* The page this build originally skipped. A static file cannot execute Python, so
   when it is opened as a plain file this tab explains that and hands over the
   exact command; served by `run.py --serve` the button actually starts a scan. */
let ST = null, POLL = null, SEL = {market:"CA", regions:[], industries:["wood"],
                                   as_of:null, offline:"", dry_run:false};

async function api(path, body){
  const r = await fetch(path, body ? {method:"POST",
      headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)} : {});
  const j = await r.json().catch(()=>({error:"bad response from the server"}));
  if(!r.ok) throw new Error(j.error || ("HTTP " + r.status));
  return j;
}

function renderRun(){
  const el = document.getElementById("run");
  if(!D.served){
    el.innerHTML = `
      <h2>Run a scan</h2>
      <div class="banner">
        <b>This file is read-only.</b> A static HTML page cannot execute Python, so
        the Run button needs a small local server. Start it with:
        <pre class="log" style="max-height:none">python3 run.py --serve</pre>
        then open <a href="http://127.0.0.1:8765">http://127.0.0.1:8765</a>. Every
        other tab here works offline exactly as it is.
      </div>
      <h2>Or run it from the command line</h2>
      <p class="note">Pick a market, regions and industries the same way the form
        would. A run scoped to regions writes its own report files, so it will not
        overwrite the full market report.</p>
      <pre class="log" style="max-height:none"># Canada, Ontario + Quebec, wood
python3 run.py --regions ON,QC --industries wood

# United States, North Carolina + Virginia
python3 run.py --config config-us.yaml --regions NC,VA --industries wood

# See what it would query first, without spending an API call
python3 run.py --plan --regions ON,QC</pre>`;
    return;
  }
  el.innerHTML = `
    <h2>Run a scan</h2>
    <p class="note" id="runIntro">Loading the real configuration&hellip;</p>
    <div id="runForm"></div>
    <div id="runWhere"></div>`;
  loadState();
}

async function loadState(){
  try { ST = await api("/api/state"); }
  catch(e){ document.getElementById("runIntro").innerHTML =
      `<span style="color:var(--red)">Cannot reach the server: ${esc(e.message)}</span>`;
    return; }

  const m = ST.markets.find(x=>x.code===SEL.market) || ST.markets[0];
  SEL.market = m.code;
  if(!SEL.as_of) SEL.as_of = ST.today;
  if(!SEL._touchedRegions) SEL.regions = (m.default_regions||[]).slice();
  document.getElementById("runIntro").innerHTML =
    `Registry v${esc(ST.registry_version)} &middot; fingerprint
     <code>${esc(ST.registry_fingerprint||"-")}</code> &middot;
     ANTHROPIC_API_KEY ${ST.api_key_present
       ? '<b style="color:#2c7a4b">set</b>'
       : '<b style="color:var(--red)">not set</b> &mdash; live scans disabled, but you can re-score saved signals'}`;
  drawForm();
}

function drawForm(){
  const m = ST.markets.find(x=>x.code===SEL.market);
  const host = document.getElementById("runForm");

  const marketOpts = ST.markets.map(x=>`
    <label class="opt ${x.code===SEL.market?"sel":""}">
      <input type="radio" name="mk" value="${x.code}" ${x.code===SEL.market?"checked":""}>
      ${esc(x.label)} <span class="sm">${x.approved_sources} sources</span>
    </label>`).join("");

  const regionOpts = m.regions.map(r=>`
    <label class="opt ${SEL.regions.includes(r.code)?"sel":""}">
      <input type="checkbox" class="rg" value="${r.code}"
             ${SEL.regions.includes(r.code)?"checked":""}>
      ${esc(r.label)} <span class="sm">&times;${r.boost}</span>
    </label>`).join("");

  const indOpts = D.sources.length ? ST.industries.map(i=>`
    <label class="opt ${SEL.industries.includes(i.code)?"sel":""} ${i.enabled?"":"off"}"
           title="${esc(i.enabled?"":"Not yet verified in this sector - "+i.note)}">
      <input type="checkbox" class="ind" value="${i.code}"
             ${SEL.industries.includes(i.code)?"checked":""} ${i.enabled?"":"disabled"}>
      ${esc(i.label)} ${i.enabled?"":'<span class="sm">not verified yet</span>'}
    </label>`).join("") : "";

  const files = (m.offline_files||[]);
  host.innerHTML = `
    <div class="grid2">
      <div>
        <fieldset><legend>Market</legend><div class="opts">${marketOpts}</div></fieldset>
        <fieldset><legend>Regions &mdash; none selected means the whole market</legend>
          <div class="opts">${regionOpts}</div>
          <p class="note" style="margin-bottom:0">The multiplier is each region's
            scoring boost. Selecting regions also drops sources scoped to other
            regions and names your choice in every query.</p>
        </fieldset>
        <fieldset><legend>Industry</legend><div class="opts">${indOpts}</div>
          <p class="note" style="margin-bottom:0">Glass and stone are in the
            registry but nothing has been verified in those sectors yet.</p>
        </fieldset>
      </div>
      <div>
        <fieldset><legend>Date this run</legend>
          <input type="date" id="asOf" value="${esc(SEL.as_of)}">
          <p class="note" style="margin-bottom:0">Decides the rotation (tier A every
            run, B on even ISO weeks, C monthly) and the report filename.</p>
        </fieldset>
        <fieldset><legend>Source of signals</legend>
          <label class="opt ${SEL.offline?"":"sel"}" style="margin-bottom:6px">
            <input type="radio" name="src" value="" ${SEL.offline?"":"checked"}
                   ${ST.api_key_present?"":"disabled"}>
            Live scan <span class="sm">${ST.api_key_present?"searches the web":"needs ANTHROPIC_API_KEY"}</span>
          </label>
          <div class="opts">
            ${files.map(f=>`<label class="opt ${SEL.offline===f?"sel":""}">
               <input type="radio" name="src" value="${esc(f)}" ${SEL.offline===f?"checked":""}>
               re-score <span class="sm">${esc(f.replace("signals-","").replace(".json",""))}</span>
             </label>`).join("") || '<span class="note">no saved signal files yet</span>'}
          </div>
        </fieldset>
        <fieldset><legend>Options</legend>
          <label class="opt ${SEL.dry_run?"sel":""}">
            <input type="checkbox" id="dry" ${SEL.dry_run?"checked":""}>
            Dry run <span class="sm">report, but leave the ledger untouched</span>
          </label>
        </fieldset>
        <div class="bar" style="margin-top:4px">
          <button class="alt" id="btnPlan">Preview what it will query</button>
          <button class="go" id="btnRun" ${ST.busy?"disabled":""}>
            ${ST.busy?"a run is in progress…":"Run scan"}</button>
        </div>
      </div>
    </div>
    <div id="planOut"></div>
    <div id="jobOut"></div>`;

  host.querySelectorAll('input[name=mk]').forEach(r=>r.onchange=()=>{
    SEL.market=r.value; SEL._touchedRegions=false; SEL.offline="";
    document.getElementById("planOut").innerHTML="";
    loadState();
  });
  host.querySelectorAll('.rg').forEach(c=>c.onchange=()=>{
    SEL._touchedRegions=true;
    SEL.regions=[...host.querySelectorAll('.rg:checked')].map(x=>x.value);
    drawForm();
  });
  host.querySelectorAll('.ind').forEach(c=>c.onchange=()=>{
    SEL.industries=[...host.querySelectorAll('.ind:checked')].map(x=>x.value);
    drawForm();
  });
  host.querySelectorAll('input[name=src]').forEach(r=>r.onchange=()=>{
    SEL.offline=r.value; drawForm();
  });
  document.getElementById("asOf").onchange=e=>{SEL.as_of=e.target.value;};
  document.getElementById("dry").onchange=e=>{SEL.dry_run=e.target.checked;};
  document.getElementById("btnPlan").onclick=doPlan;
  document.getElementById("btnRun").onclick=doRun;
}

async function doPlan(){
  const out=document.getElementById("planOut");
  out.innerHTML='<p class="note">Working out the plan…</p>';
  SEL.as_of=document.getElementById("asOf").value;
  let p;
  try { p = await api("/api/plan", SEL); }
  catch(e){ out.innerHTML=`<div class="banner"><b>${esc(e.message)}</b></div>`; return; }
  if(p.error){ out.innerHTML=`<div class="banner"><b>${esc(p.error)}</b></div>`; return; }
  out.innerHTML=`
    <h2>It will run these ${p.queries.length} queries</h2>
    <div class="cards">
      ${card(p.selected,"sources selected","matching your filters")}
      ${card(p.queries.length+"/"+p.budget,"queries","of the search budget")}
      ${card(p.active_tiers.join("+"),"tiers","ISO week "+p.iso_week)}
      ${card(p.cut.length,"below the cut","selected but out of budget")}
    </div>
    <div class="wrap"><table>
      <tr><th class="num">#</th><th>Source</th><th>Acc</th><th>T</th><th>Query</th></tr>
      ${p.queries.map(q=>`<tr><td class="num">${q.n}</td>
        <td>${esc(q.source)}</td><td style="font-size:11px">${esc(q.access)}</td>
        <td>${esc(q.tier)}</td><td style="font-size:11.5px">${esc(q.query)}</td></tr>`).join("")}
    </table></div>
    <p class="note">Nothing has run. Registry fingerprint
      <code>${esc(p.fingerprint)}</code> &mdash; the same fingerprint and date will
      always produce this exact list.</p>`;
}

async function doRun(){
  SEL.as_of=document.getElementById("asOf").value;
  const btn=document.getElementById("btnRun");
  btn.disabled=true; btn.textContent="starting…";
  const out=document.getElementById("jobOut");
  let job;
  try { job = await api("/api/run", SEL); }
  catch(e){
    out.innerHTML=`<div class="banner"><b>Could not start:</b> ${esc(e.message)}</div>`;
    btn.disabled=false; btn.textContent="Run scan"; return;
  }
  document.getElementById("planOut").innerHTML="";
  watch(job.id);
}

function watch(id){
  if(POLL) clearInterval(POLL);
  const out=document.getElementById("jobOut");
  const tick=async()=>{
    let j;
    try { j = await api("/api/job/"+id); }
    catch(e){ clearInterval(POLL); return; }
    const dot = j.status==="running"?"run":(j.status==="done"?"done":"fail");
    const label = j.status==="running"?"running":(j.status==="done"?"finished":"failed");
    /* A live scan is one blocking API call that can take well over a minute, so
       the log sits still and the page reads as hung. An elapsed counter that
       keeps moving is the difference between "it is working" and "it has
       crashed" - which matters most when someone is watching over your shoulder. */
    const started = new Date(j.started);
    const secs = Math.max(0, Math.round(((j.finished ? new Date(j.finished) : new Date())
                                         - started) / 1000));
    const clock = secs < 60 ? secs + "s" : Math.floor(secs/60) + "m " + (secs%60) + "s";
    const searching = j.status === "running" && j.lines.join("\n").indexOf("searching...") >= 0;
    out.innerHTML=`
      <h2><span class="dot ${dot}"></span>Run ${esc(label)}
        <span style="font-weight:400;color:#888;font-size:14px">${clock}</span></h2>
      <p class="note">${esc(j.summary)}<br>started ${esc(j.started)}
        ${j.finished ? " \u00b7 finished " + esc(j.finished) : ""}
        ${j.returncode!==null&&j.returncode!==0 ? ' \u00b7 <b style="color:var(--red)">exit '+j.returncode+"</b>" : ""}</p>
      ${searching ? '<div class="banner"><b>Searching the web now.</b> One API call '
        + 'covering every query listed below. This usually takes 30-90 seconds; the '
        + 'log fills in as soon as the model returns.</div>' : ""}
      <pre class="log" id="logBox">${j.lines.map(l=>esc(l)).join("\n")}</pre>
      ${j.artefacts.length?`<h2>Files it produced</h2><div class="opts">${
        j.artefacts.map(a=>`<a class="opt" href="/${esc(a)}" target="_blank" rel="noopener">${
          esc(a.replace("reports/",""))}</a>`).join("")}</div>`:""}
      ${j.status!=="running"?`<div class="bar" style="margin-top:14px">
        <button class="alt" onclick="location.reload()">Reload the console with this run in it</button>
      </div>`:""}`;
    const box=document.getElementById("logBox");
    if(box) box.scrollTop=box.scrollHeight;
    if(j.status!=="running"){
      clearInterval(POLL); POLL=null;
      const b=document.getElementById("btnRun");
      if(b){ b.disabled=false; b.textContent="Run scan"; }
    }
  };
  tick();
  POLL=setInterval(tick, 500);
}

renderRun();
renderReport(); renderHistory(); renderSources(); renderFeedback(); renderRuns();
</script></body></html>
"""
