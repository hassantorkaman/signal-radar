"""
Outcome validation - did the companies we flagged actually do anything?

Signal collection asks "who looks like they are about to buy?"
This module asks the opposite question, in hindsight: "of the companies we
flagged over the last three months, which ones demonstrably acted?"

It rereads past signal files, rebuilds the list of companies we surfaced,
researches each one for public evidence of a purchase, an RFQ or project
movement, and produces a precision report.

WHY THIS MATTERS MORE THAN ANOTHER WEEK OF SIGNALS
--------------------------------------------------
1. It converts the ROI section of the proposal from estimates into measurement.
2. It separates two things that are otherwise confused: whether the RADAR is
   finding the right companies, and whether SALES is acting on them. A company
   that bought a competitor's machine proves the signal was correct and the
   follow-up was not. That distinction matters to everyone in the review.
3. It produces competitive intelligence as a by-product - every confirmed
   install names a brand, so losses become visible and countable.

THE HONESTY CONSTRAINT - READ THIS BEFORE QUOTING ANY NUMBER
------------------------------------------------------------
Most machinery purchases by small and mid-sized shops are never announced
publicly. This module can only see what somebody chose to publish.

So the confirmed rate is a FLOOR, not the true conversion rate:
    "at least X% of flagged companies demonstrably acted"
and never:
    "only X% of flagged companies bought anything".

`no_evidence` is the expected majority result and means nothing on its own.
The module refuses to compute a conversion rate that treats it as a negative.
Complete measurement requires CRM records and reviewer feedback; this is the best
public-data proxy available inside the pilot's governance scope.
"""

from __future__ import annotations
import datetime, json, pathlib, re
from collections import Counter

import yaml


# ---------------------------------------------------------------------------
# Gathering past leads
# ---------------------------------------------------------------------------
def _market_suffix(cfg):
    """Signal files for a non-default market are suffixed, e.g. signals-2026-09-16-us.json."""
    market = (cfg or {}).get("market")
    return f"-{market.lower()}" if market else ""


def past_companies(data_dir="data", cfg=None, today=None, since_days=None):
    """
    Rebuild the list of companies we surfaced in past signal files.

    Returns a list of dicts, one per company, each carrying every signal we
    recorded for it and the date we first flagged it.

    Three filters matter here, all of them learned from the first real run:

    1. MARKET. A Canada run must not pull US companies into its roster, and
       vice versa. Files are matched on the market suffix.
    2. SIGNAL DATE, not just run date. Signal files can contain entries the
       validator rejected at scan time (stale dates, out-of-window). Those are
       still on disk, so a signal dated 2022 was appearing in a 90-day roster.
       Each signal is now re-checked against the window on its own date.
    3. AGGREGATES. Entries like "CNC programmer roles, various (ON)" or
       "US OEM reshoring cohort" are not companies and cannot be validated -
       there is nobody to look up. Filtered by `exclude_company_patterns`.
    """
    cfg = cfg or {}
    conf = cfg.get("outcome_validation") or {}
    today = today or datetime.date.today()
    window = int(since_days or conf.get("lookback_days", 90))
    cutoff = today - datetime.timedelta(days=window)

    skip_signals = set(conf.get("exclude_signal_types") or [])
    skip_types = set(conf.get("exclude_company_types") or [])
    skip_patterns = [p.lower() for p in (conf.get("exclude_company_patterns") or [])]
    suffix = _market_suffix(cfg)

    by_company: dict[str, dict] = {}
    skipped = Counter()
    for path in sorted(pathlib.Path(data_dir).glob("signals-*.json")):
        if path.stem.endswith("-rejected"):
            continue
        m = re.search(r"signals-(\d{4}-\d{2}-\d{2})(.*)$", path.stem)
        if not m:
            continue
        if m.group(2).lower() != suffix:       # wrong market
            continue
        run_date = datetime.date.fromisoformat(m.group(1))
        if run_date < cutoff:
            continue
        try:
            signals = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for s in signals:
            if s.get("signal_type") in skip_signals:
                skipped["signal_type"] += 1
                continue
            if s.get("company_type") in skip_types:
                skipped["company_type"] += 1
                continue
            name = s.get("company")
            if not name:
                continue
            # signal must itself fall inside the window - catches entries the
            # scan-time validator rejected but that remain in the file
            try:
                if datetime.date.fromisoformat(str(s.get("date", ""))[:10]) < cutoff:
                    skipped["stale_signal"] += 1
                    continue
            except ValueError:
                skipped["bad_date"] += 1
                continue
            if any(p in name.lower() for p in skip_patterns):
                skipped["aggregate"] += 1
                continue
            rec = by_company.setdefault(name, {
                "company": name,
                "region": s.get("region"),
                "company_type": s.get("company_type", "unknown"),
                "first_flagged": s.get("date", m.group(1)),
                "runs": set(),
                "signals": [],
            })
            rec["runs"].add(m.group(1))
            rec["signals"].append({
                "signal_type": s.get("signal_type"),
                "date": s.get("date"),
                "summary": s.get("summary"),
                "url": s.get("url"),
            })
            if s.get("date", "9999") < rec["first_flagged"]:
                rec["first_flagged"] = s["date"]

    out = []
    for rec in by_company.values():
        rec["runs"] = sorted(rec["runs"])
        rec["weeks_since_flagged"] = max(
            0, (today - datetime.date.fromisoformat(rec["first_flagged"][:10])).days // 7)
        out.append(rec)
    out.sort(key=lambda r: r["first_flagged"])
    if skipped:
        print("  roster filters: " + ", ".join(f"{k}={v}" for k, v in sorted(skipped.items())))
    return out


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------
def build_validation_prompt(companies, registry, cfg, today=None):
    """Build the research prompt for a validation pass."""
    today = today or datetime.date.today().isoformat()
    ours = ", ".join(registry.get("our_brands", []))
    comps = ", ".join(registry.get("competitor_brands", []))
    ev = registry.get("evidence_types", {})
    ev_lines = "\n".join(
        f"  {k:<28} -> outcome: {v.get('outcome'):<18} confidence: {v.get('confidence')}"
        for k, v in ev.items())

    src_lines = []
    for cat_name, cat in (registry.get("categories") or {}).items():
        src_lines.append(f"\n[{cat.get('priority','medium').upper()}] {cat_name.replace('_',' ').upper()}")
        if cat.get("why"):
            src_lines.append(f"  {' '.join(cat['why'].split())}")
        for s in cat.get("sources", []) or []:
            line = f"  - {s['name']}"
            if s.get("url"):
                line += f" ({s['url']})"
            src_lines.append(line)
            if s.get("look_for"):
                src_lines.append(f"      look for: {' '.join(s['look_for'].split())}")

    roster = "\n".join(
        f"  {i}. {c['company']}  [{c.get('region','?')}] "
        f"first flagged {c['first_flagged']} ({c['weeks_since_flagged']} weeks ago) - "
        + "; ".join(f"{s['signal_type']}: {' '.join((s.get('summary') or '').split())[:150]}"
                    for s in c["signals"][:2])
        for i, c in enumerate(companies, 1))

    return f"""Today is {today}.

ROLE
You are verifying, in hindsight, what happened to a list of companies that were
previously flagged as likely machinery buyers. You are NOT looking for new
leads. For each company below, you are answering exactly one question:

    Is there public evidence that this company bought machinery, issued an RFQ,
    or moved its project forward since we flagged it?

COMPANIES TO CHECK
{roster}

WHERE TO LOOK
{chr(10).join(src_lines)}

BRAND INTELLIGENCE
  Our group's brands: {ours}
  Competitor brands:  {comps}
  If you find an installation, ALWAYS record the brand. A confirmed purchase
  from a competitor is a valuable finding, not a failure - it proves the signal
  was correct. Record it as plainly as a win.

EVIDENCE TYPES - use exactly these
{ev_lines}

HARD RULES
  1. Search each company by name. Do not generalise from the industry.
  2. The evidence must post-date the signal date shown above. A machine the
     company already owned before we flagged it is not a conversion - say so.
  3. Never infer a purchase from a company merely looking busy, hiring
     generally, or being mentioned in an article. You need something specific.
  4. If you find nothing, return "no_evidence" for that company. That is the
     expected result for most of them and it is a valid, useful answer.
     DO NOT invent weak evidence to avoid an empty result.
  5. No personal information. Company-level facts only. If a source names an
     individual, describe the company action without the person's name.
  6. Link to the specific page that carries the evidence.
  7. One row per company. Every company in the list above gets exactly one row,
     including the ones where you found nothing.

OUTPUT - return ONLY a JSON array, no prose.
[
  {{
    "company":       str,   # exactly as written in the list above
    "evidence_type": str,   # one of the evidence types listed
    "outcome":       str,   # the matching outcome for that evidence type
    "brand":         str,   # machine brand if known, else ""
    "won_by":        str,   # "us" | "competitor" | "unknown" | ""
    "date":          str,   # YYYY-MM-DD of the evidence, "" if none
    "detail":        str,   # one factual sentence, or why nothing was found
    "url":           str,   # link to the evidence, "" if none
    "confidence":    str    # high | medium | low | none
  }}
]
Return the JSON array now."""


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
def summarize(outcomes, companies=None):
    """Compute the precision metrics, with the floor caveat built in."""
    total = len(outcomes)
    by_outcome = Counter(o.get("outcome", "unknown") for o in outcomes)
    by_evidence = Counter(o.get("evidence_type", "no_evidence") for o in outcomes)
    by_won = Counter(o.get("won_by") or "unknown"
                     for o in outcomes if o.get("outcome") in ("purchased", "likely_purchased"))

    confirmed = by_outcome.get("purchased", 0)
    likely = by_outcome.get("likely_purchased", 0)
    rfq = by_outcome.get("rfq_issued", 0)
    active = by_outcome.get("active", 0)
    stalled = by_outcome.get("stalled", 0)
    unknown = by_outcome.get("unknown", 0)

    acted = confirmed + likely + rfq
    return {
        "companies_reviewed": total,
        "confirmed_purchase": confirmed,
        "likely_purchase": likely,
        "rfq_issued": rfq,
        "project_active": active,
        "stalled": stalled,
        "no_public_evidence": unknown,
        "demonstrably_acted": acted,
        "acted_floor_pct": round(100 * acted / total, 1) if total else 0.0,
        "won_by": dict(by_won),
        "by_evidence": dict(by_evidence),
        "caveat": (
            "This is a FLOOR, not a conversion rate. Most shop machinery purchases "
            "are never announced publicly, so companies in 'no public evidence' may "
            "well have bought. Read as 'at least N% demonstrably acted'. Never as "
            "'only N% bought'."
        ),
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
_OUTCOME_LABEL = {
    "purchased": "[BOUGHT]", "likely_purchased": "[LIKELY]", "rfq_issued": "[RFQ]",
    "active": "[ACTIVE]", "stalled": "[STALLED]", "unknown": "[no evidence]",
}
_ORDER = ["purchased", "rfq_issued", "likely_purchased", "active", "stalled", "unknown"]


def render_outcome_report(outcomes, metrics, companies, out_dir="reports",
                          today=None, market=None, window_days=90):
    today = today or datetime.date.today().isoformat()
    out = pathlib.Path(out_dir); out.mkdir(exist_ok=True)
    slug = f"{market.lower()}-" if market else ""
    label = f"{market} " if market else ""

    first_flagged = {c["company"]: c for c in (companies or [])}
    ordered = sorted(outcomes, key=lambda o: (_ORDER.index(o.get("outcome", "unknown"))
                                              if o.get("outcome") in _ORDER else 99))
    m = metrics
    md = [
        f"# {label}Outcome Review - {today}",
        f"\nLooking back {window_days} days at companies previously flagged by the radar.\n",
        "## What happened to the leads\n",
        f"| Result | Companies |",
        f"|---|---|",
        f"| Confirmed purchase | {m['confirmed_purchase']} |",
        f"| Likely purchase | {m['likely_purchase']} |",
        f"| RFQ issued | {m['rfq_issued']} |",
        f"| Project active, no equipment decision yet | {m['project_active']} |",
        f"| Stalled or cancelled | {m['stalled']} |",
        f"| No public evidence | {m['no_public_evidence']} |",
        f"| **Reviewed** | **{m['companies_reviewed']}** |",
        f"\n**At least {m['acted_floor_pct']}% of flagged companies demonstrably acted** "
        f"({m['demonstrably_acted']} of {m['companies_reviewed']}).\n",
        f"> {m['caveat']}\n",
    ]
    if m["won_by"]:
        md.append("### Who won the deals we can see\n")
        for k, v in sorted(m["won_by"].items(), key=lambda x: -x[1]):
            md.append(f"- {k}: {v}")
        md.append("")

    md.append("\n## Company by company\n")
    for o in ordered:
        c = first_flagged.get(o.get("company"), {})
        lab = _OUTCOME_LABEL.get(o.get("outcome", "unknown"), "[?]")
        md.append(f"\n### {lab} {o.get('company')}")
        if c:
            md.append(f"- Flagged {c.get('first_flagged','?')} "
                      f"({c.get('weeks_since_flagged','?')} weeks ago), {c.get('region','?')}")
        bits = [f"evidence: {o.get('evidence_type','no_evidence')}"]
        if o.get("brand"):
            bits.append(f"brand: {o['brand']}")
        if o.get("won_by"):
            bits.append(f"won by: {o['won_by']}")
        if o.get("date"):
            bits.append(o["date"])
        md.append(f"- {' | '.join(bits)} (confidence: {o.get('confidence','none')})")
        md.append(f"- {o.get('detail','')}")
        if o.get("url"):
            md.append(f"- [evidence]({o['url']})")

    md.append("\n---\n*Outcome review generated by Signal Radar. "
              "Public evidence only - confirm against CRM before drawing conclusions.*")
    md_path = out / f"{today}-{slug}outcome-review.md"
    md_path.write_text("\n".join(md), encoding="utf-8")
    print(f"outcome review: {md_path}")
    return md_path


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def validate_outcomes(cfg, data_dir="data", out_dir="reports", base_dir=".",
                      since_days=None, today=None, offline=None):
    """
    Run a validation pass. With `offline` pointing at a saved outcomes JSON,
    skips the API call and just scores and renders.
    """
    today_d = today or datetime.date.today()
    today_s = today_d.isoformat()
    conf = cfg.get("outcome_validation") or {}
    reg_path = pathlib.Path(base_dir) / conf.get("source_registry", "sources/validation-sources.yaml")
    registry = yaml.safe_load(reg_path.read_text(encoding="utf-8"))

    companies = past_companies(data_dir, cfg, today_d, since_days)
    if not companies:
        print("outcome validation: no past companies found in the window")
        return [], {}
    window = int(since_days or conf.get("lookback_days", 90))
    print(f"outcome validation: {len(companies)} companies from the last {window} days")

    if offline:
        outcomes = json.loads(pathlib.Path(offline).read_text(encoding="utf-8"))
    else:
        import anthropic
        client = anthropic.Anthropic()
        prompt = build_validation_prompt(companies, registry, cfg, today_s)
        resp = client.messages.create(
            model=cfg.get("model", "claude-sonnet-5"),
            max_tokens=8000,
            tools=[{"type": "web_search_20250305", "name": "web_search",
                    "max_uses": int(conf.get("max_searches_per_run", 25))}],
            messages=[{"role": "user", "content": prompt}],
        )
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        mm = re.search(r"\[.*\]", text, re.DOTALL)
        if not mm:
            raise RuntimeError(f"No JSON array in model output:\n{text[:500]}")
        outcomes = json.loads(mm.group(0))
        op = pathlib.Path(data_dir) / f"outcomes-{today_s}.json"
        op.write_text(json.dumps(outcomes, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"outcome validation: {len(outcomes)} results -> {op}")

    metrics = summarize(outcomes, companies)
    render_outcome_report(outcomes, metrics, companies, out_dir, today_s,
                          cfg.get("market"), window)
    return outcomes, metrics
