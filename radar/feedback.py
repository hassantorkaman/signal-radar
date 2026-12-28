"""Capture structured feedback on reviewed sales opportunities.

The five fields capture prior awareness, relevance, outreach, stage and notes.
A pre-filled table limits reviewer effort. An unanswered row remains unknown,
not a negative response. These measures support evaluation without proving
commercial attribution or return on investment.
"""
import csv, datetime, io, json, pathlib

FIELDS = ["knew", "relevant", "contacted", "stage", "note"]
STAGES = ["no reply", "conversation", "quote", "order", "not interested"]

QUESTIONS = {
    "knew": "Did you already know about this company before the report?",
    "relevant": "Is this a real prospect for us?",
    "contacted": "Have you contacted them since the report?",
    "stage": f"If contacted, where did it get to? ({' / '.join(STAGES)})",
    "note": "Anything we got wrong, or context we are missing?",
}


# ------------------------------------------------------------------- outgoing

def rows_for(leads, open_items=None):
    """One row per company a salesperson could act on. Levers are excluded."""
    out = []
    for l in list(leads) + list(open_items or []):
        out.append({
            "company": l["company"],
            "region": (l["signals"][0].get("region") if l.get("signals") else ""),
            "tier": l.get("tier", ""),
            "score": l.get("display_score", l.get("score")),
            "why": (l["signals"][0].get("signal_type") if l.get("signals") else ""),
            "status": l.get("novelty", "NEW"),
        })
    return out


def render_markdown(rows, run_date, market="CA"):
    """The table to paste into the weekly email."""
    mkt = {"CA": "Canada", "US": "US", "NC": "North Carolina"}.get(market, market)
    head = [
        f"## Feedback - {mkt} list, {run_date}",
        "",
        "Five columns per row. **A blank row tells us nobody looked at it, which is "
        "also useful** - please do not fill in a guess.",
        "",
        "| Company | Region | Tier | Why it is listed | Knew already? | Real prospect? "
        "| Contacted? | Stage | Anything we got wrong |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        head.append(f"| {r['company']} | {r['region']} | {r['tier']} | {r['why']} "
                    f"| | | | | |")
    head += [
        "",
        f"Stage options: {' / '.join(STAGES)}",
        "",
        "The first column is the one that matters most to us. If most of these are "
        "companies you already knew, the ranking needs work and we would rather find "
        "that out now than defend it later.",
    ]
    return "\n".join(head)


def render_csv(rows, run_date, market="CA"):
    """Same table as CSV, for anyone who would rather reply in a spreadsheet."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["run_date", "market", "company", "region", "tier", "score",
                "why_listed", "status", "knew", "relevant", "contacted", "stage", "note"])
    for r in rows:
        w.writerow([run_date, market, r["company"], r["region"], r["tier"], r["score"],
                    r["why"], r["status"], "", "", "", "", ""])
    return buf.getvalue()


def write(rows, run_date, market="CA", out_dir="reports", label=None):
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    slug = "" if market == "CA" else f"-{market.lower()}"
    if label:
        slug = f"{slug}-{label}"
    md = out / f"{run_date}{slug}-feedback.md"
    cs = out / f"{run_date}{slug}-feedback.csv"
    md.write_text(render_markdown(rows, run_date, market), encoding="utf-8")
    cs.write_text(render_csv(rows, run_date, market), encoding="utf-8")
    return md, cs


# ------------------------------------------------------------------- incoming

def _yn(v):
    """Parse a yes/no answer. Returns True, False or None - None means unanswered."""
    s = str(v or "").strip().lower()
    if s in ("y", "yes", "true", "1", "oui"):
        return True
    if s in ("n", "no", "false", "0", "non"):
        return False
    return None


def ingest(path, market="CA", ledger_path="data/history.json",
           store="data/feedback.json"):
    """
    Read a returned CSV, store it, and log outreach into the history ledger.

    The ledger write is the point: once `contacted` is recorded, the report can
    say a company was or was not contacted as a fact instead of hedging with
    "no outreach recorded".
    """
    from . import history

    rows = list(csv.DictReader(pathlib.Path(path).read_text(encoding="utf-8-sig")
                               .splitlines()))
    store_p = pathlib.Path(store)
    existing = []
    if store_p.exists():
        try:
            existing = json.loads(store_p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            existing = []

    kept, logged, blank = [], 0, 0
    for r in rows:
        answers = {f: r.get(f, "") for f in FIELDS}
        if not any(str(v).strip() for v in answers.values()):
            blank += 1
            continue
        rec = {
            "run_date": r.get("run_date"),
            "market": r.get("market") or market,
            "company": r.get("company"),
            "knew": _yn(answers["knew"]),
            "relevant": _yn(answers["relevant"]),
            "contacted": _yn(answers["contacted"]),
            "stage": (answers["stage"] or "").strip().lower() or None,
            "note": (answers["note"] or "").strip() or None,
            "received": datetime.date.today().isoformat(),
        }
        kept.append(rec)
        if rec["contacted"]:
            note = rec["stage"] or "contacted"
            if history.log_outreach(rec["company"], run_date=rec["run_date"],
                                    note=note, market=rec["market"],
                                    ledger_path=ledger_path):
                logged += 1

    # Replace rather than append on (run_date, market, company). Ingesting a
    # A corrected reply may contain additional information received later
    # later - and appending would double-count it. Two ingests of five answers
    # produced ten stored rows and halved the apparent new-lead rate, which is
    # exactly the wrong direction for a number this one matters.
    def key(r):
        return (r.get("run_date"), r.get("market"), r.get("company"))
    merged = {key(r): r for r in existing}
    replaced = sum(1 for r in kept if key(r) in merged)
    for r in kept:
        merged[key(r)] = r

    store_p.parent.mkdir(parents=True, exist_ok=True)
    store_p.write_text(json.dumps(list(merged.values()), indent=2, ensure_ascii=False),
                       encoding="utf-8")
    return {"rows": len(rows), "answered": len(kept), "blank": blank,
            "outreach_logged": logged, "replaced": replaced,
            "total_on_file": len(merged), "store": str(store_p)}


# -------------------------------------------------------------------- metrics

def metrics(store="data/feedback.json", market=None):
    """
    The four numbers this loop exists to produce.

    Every rate is reported over ANSWERED rows only, with the answered count
    alongside, because a rate off three replies is not a rate. Unanswered rows are
    never counted as a "no" - that would quietly flatter the radar.
    """
    p = pathlib.Path(store)
    if not p.exists():
        return None
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if market:
        rows = [r for r in rows if r.get("market") == market]
    if not rows:
        return None

    def rate(field, want=True):
        vals = [r[field] for r in rows if r.get(field) is not None]
        if not vals:
            return None, 0
        return round(100 * sum(1 for v in vals if v is want) / len(vals)), len(vals)

    new_rate, new_n = rate("knew", want=False)       # did NOT already know = new
    prec, prec_n = rate("relevant", want=True)
    cont, cont_n = rate("contacted", want=True)

    stages = {}
    for r in rows:
        if r.get("stage"):
            stages[r["stage"]] = stages.get(r["stage"], 0) + 1
    convo = sum(v for k, v in stages.items()
                if k in ("conversation", "quote", "order"))
    contacted_n = sum(1 for r in rows if r.get("contacted"))

    return {
        "responses": len(rows),
        "new_lead_rate_pct": new_rate, "new_lead_n": new_n,
        "precision_pct": prec, "precision_n": prec_n,
        "contact_rate_pct": cont, "contact_n": cont_n,
        "stages": stages,
        "contact_to_conversation_pct": (round(100 * convo / contacted_n)
                                       if contacted_n else None),
        "contacted_total": contacted_n,
        "caveat": ("Rates are over answered rows only. A blank row is not a 'no' - "
                   "'nobody replied' and 'no, I knew them already' are different "
                   "facts. Quote the n alongside every percentage."),
    }


def render_metrics(m):
    if not m:
        return ("No feedback returned yet. Send the table with the weekly list and "
                "ingest the reply with:  python3 run.py --ingest-feedback <file.csv>")
    out = [f"{m['responses']} feedback rows on file", ""]
    def line(label, pct, n, note=""):
        if pct is None:
            out.append(f"  {label:<28} not yet answered")
        else:
            out.append(f"  {label:<28} {pct:>3}%   (n={n}) {note}")
    line("new to sales", m["new_lead_rate_pct"], m["new_lead_n"],
         "<- the January number")
    line("judged a real prospect", m["precision_pct"], m["precision_n"])
    line("contacted", m["contact_rate_pct"], m["contact_n"])
    line("contact -> conversation+", m["contact_to_conversation_pct"],
         m["contacted_total"])
    if m["stages"]:
        out += ["", "  stages: " + ", ".join(f"{k}={v}" for k, v in
                                             sorted(m["stages"].items()))]
    out += ["", f"  {m['caveat']}"]
    return "\n".join(out)
