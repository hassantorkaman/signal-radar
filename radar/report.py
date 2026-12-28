"""
Render scored leads to Markdown + HTML in reports/.

Market levers
-------------
Some signals describe the whole market rather than one company - a tax change,
a funding programme opening, a machinery show. They score low by design
(funding_program carries a weight of 8), so under a straight ranking they sink
to the bottom of the report where nobody reads them.

That is a presentation problem, not a scoring problem. Three consecutive
Canadian runs (Sept 9, 16, 23) buried an item that was commercially the most
useful thing in the report - most sharply on Sept 23, when the proposed
Productivity Mega Deduction, which would let a buyer expense 100% of a machine
in the year of purchase, ranked 11th of 14.

So the renderer splits them out and reports them ABOVE the company ranking.
Scores are untouched; only placement changes. Controlled by `market_levers` in
the config - remove that block and the report renders exactly as before.

Novelty sections
----------------
A second split, driven by radar/history.py: companies with nothing new since
they were last reported drop out of the ranking into a section at the bottom,
"Previously reported - still worth attention". Companies carrying genuinely new
news stay in the ranking and are marked UPDATED with the new item named.

The main list is therefore what changed this week. The bottom section is the
cost-of-inaction record - Northfield Panel, five appearances, 13 weeks open, decayed
WATCH to MONITOR, never contacted - which reads far better gathered in one
place than scattered through a ranking.
"""
import datetime, html, json, pathlib

TIER_EMOJI = {"HOT": "[HOT]", "WATCH": "[WATCH]", "MONITOR": "[monitor]"}
TIER_COLOR = {"HOT": "#b01513", "WATCH": "#c77b00", "MONITOR": "#777777"}

OPEN_HEADING = "Previously reported - still worth attention"
OPEN_NOTE = (
    "These companies were reported in an earlier week and nothing has changed since. "
    "They are held here rather than repeated in the ranking above, so the main list "
    "stays a list of what is new. Weeks open and appearance counts are the "
    "cost-of-inaction record."
)

DEFAULT_LEVER_HEADING = "Market levers this week"
DEFAULT_LEVER_NOTE = (
    "Items affecting every prospect rather than one company. These score low under "
    "the current weighting but are often the most useful thing in the report - shown "
    "here rather than buried in the ranking."
)


def _score_text(lead):
    """Show the normalised 0-100 score when the config provides one."""
    if "display_score" in lead:
        return f"{lead['display_score']}/100 (raw {lead['score']})"
    return f"{lead['score']} pts"


def _drift(lead):
    from radar.history import tier_drift
    return tier_drift(lead)


def _open_line(lead):
    from radar.history import open_line
    return open_line(lead)


DEFAULT_CONTEXT_TYPES = ("government", "association")

CONTEXT_HEADING = "Sector context - not leads"
CONTEXT_NOTE = (
    "Statistics, surveys and industry-body material. Nobody here is a prospect: "
    "there is no company to call. Reported separately so the ranking above stays "
    "a list of companies a salesperson can act on."
)


SCREENED_HEADING = "Screened out - wrong machine family"
SCREENED_NOTE = (
    "Real wood companies with real money, whose factories contain none of our "
    "machines. Listed with the reason so a wrong call is visible and can be "
    "overruled, rather than silently dropped. Check these before ignoring them: "
    "the filter is a keyword model and it is sometimes wrong."
)
SCREENED_BELOW = 0.3


def split_screened(leads, cfg):
    """
    Pull out leads the process-fit filter demoted, and say why.

    Why this exists
    ---------------
    Demoting is not excluding, and the 2026-11-05 Canadian report proved it
    twice over. A sawmill modernisation and a pulp mill were both correctly cut
    to a 0.2 multiplier - and both still appeared in the ranked list, because a
    low score and an excluded row are different things.

    A salesperson reading a list of leads does not weigh a multiplier. They read
    six rows under "Ranked leads" and assume six companies are worth calling.
    Three of those six were upstream forestry.

    This is the same lesson as split_context(), learned again on a different
    axis: enforce the rule where the report is READ, not only where it is
    scored. The rows stay in the report, with the reason printed, because the
    filter is a keyword model that will sometimes be wrong and a human needs to
    see what it threw away.
    """
    if not (cfg or {}).get("screen_out_poor_fit", True):
        return [], leads
    floor = float((cfg or {}).get("screened_below", SCREENED_BELOW))
    screened, real = [], []
    for l in leads:
        sigs = l.get("signals") or []
        # The lead is screened only when EVERY signal was demoted. One good
        # signal is enough to keep a company in the ranking - a cabinet shop
        # that also runs a chipper is still a cabinet shop.
        fits = [s.get("process_fit", 1.0) for s in sigs]
        if fits and max(fits) < floor:
            l["screened_why"] = next(
                (s.get("process_fit_why") for s in sigs if s.get("process_fit_why")), "")
            screened.append(l)
        else:
            real.append(l)
    return screened, real


def split_context(leads, cfg):
    """
    Pull out entries that are not companies at all.

    Why this exists
    ---------------
    On 2026-10-02 the ranked list contained exactly one row: "Canadian furniture
    manufacturing sales - July data", tagged company_type: association, scored 0.6.
    That is a Statistics Canada figure, not a business. It sat under the heading
    "Ranked leads" with nothing else in the section.

    The config had already declared this impossible - `association: 0.15  # context
    only, never a lead` and the same for `government`. The scorer honoured it by
    pushing the score to near zero. The renderer did not, because a low score and
    an excluded row are different things, and only one of them keeps a non-company
    out of a list of leads.

    Penalising is not excluding. A 0.6-point row still occupies the most valuable
    space in the report, and a reader who sees a sector statistic under "leads"
    stops trusting the rest of the list - correctly.

    So the rule is now enforced where it is read, not just where it is scored: a
    company_type in `context_company_types` can never enter the ranking.
    """
    types = set((cfg or {}).get("context_company_types") or DEFAULT_CONTEXT_TYPES)
    if not types:
        return [], leads
    context, real = [], []
    for l in leads:
        (context if l.get("company_type") in types else real).append(l)
    return context, real


def split_levers(leads, cfg):
    """
    Separate market-lever entries from company leads.

    A lead is a lever when EVERY one of its signals is of a lever type. A company
    with a lever signal plus a real buying signal stays in the ranking, which is
    the behaviour we want - the lever never hides a genuine lead.
    """
    conf = (cfg or {}).get("market_levers") or {}
    if not conf.get("enabled"):
        return [], leads
    types = set(conf.get("signal_types") or [])
    if not types:
        return [], leads
    levers, companies = [], []
    for l in leads:
        sig_types = {s.get("signal_type") for s in l["signals"]}
        (levers if sig_types and sig_types <= types else companies).append(l)
    return levers, companies


def _novelty_tag(lead):
    """Inline marker for the main list. NEW items carry no marker - they are the default."""
    if lead.get("novelty") == "UPDATED":
        return " **[UPDATED]**"
    return ""


def render(leads, out_dir="reports", today=None, market=None, cfg=None,
           open_items=None):
    today = today or datetime.date.today().isoformat()
    out = pathlib.Path(out_dir); out.mkdir(exist_ok=True)
    open_items = open_items or []
    n_sig = sum(len(l["signals"]) for l in leads) + sum(len(l["signals"]) for l in open_items)
    slug = f"{market.lower()}-" if market else ""
    # A scoped run (say Canada / ON+QC only) must not overwrite the full market
    # report - two different lists under one filename is how the wrong list gets
    # emailed. `_label` is set by --regions or --label.
    label = (cfg or {}).get("_label")
    if label:
        slug = f"{slug}{label}-"
    label = f"{market} " if market else ""

    # Order matters, and getting it wrong once already cost the levers: market
    # levers come out FIRST, because a funding programme is tagged
    # company_type: government and would otherwise be swept into "sector context"
    # and demoted - the $30M BC fund is the most useful item in the report, not
    # background reading. Only what remains is tested for being a non-company.
    levers, rest = split_levers(leads, cfg)
    context, rest = split_context(rest, cfg)
    # Screening runs LAST of the three, on what is left after levers and
    # non-companies are gone. A funding programme carries no process_fit and a
    # Statistics Canada row is not a machine-family question; running this
    # first would answer the wrong question about both.
    screened, companies = split_screened(rest, cfg)
    conf = (cfg or {}).get("market_levers") or {}
    heading = conf.get("heading", DEFAULT_LEVER_HEADING)
    note = conf.get("note", DEFAULT_LEVER_NOTE)

    n_new = sum(1 for l in companies if l.get("novelty") == "NEW")
    n_upd = sum(1 for l in companies if l.get("novelty") == "UPDATED")
    n_ctx = len(context)
    n_scr = len(screened)
    if open_items or n_upd:
        headline = (f"\n{len(companies)} companies in the ranking "
                    f"({n_new} new, {n_upd} updated) / {n_sig} signals. "
                    f"{len(open_items)} previously reported with nothing new, listed at the end."
                    + (f" {n_ctx} sector-context items are reported separately and are "
                       f"not leads." if n_ctx else "")
                    + (f" {n_scr} screened out as the wrong machine family, listed "
                       f"with reasons." if n_scr else "") + "\n"
                    f"Tiers: HOT = call this week, WATCH = queue for outreach, "
                    f"MONITOR = keep on radar.\n")
    else:
        headline = (f"\n{len(companies)} companies / {n_sig} signals. "
                    f"Tiers: HOT = call this week, WATCH = queue for outreach, "
                    f"MONITOR = keep on radar.\n")

    # ---------------------------------------------------------------- Markdown
    md = [f"# {label}Weekly Signal Report - {today}", headline]

    if levers:
        md.append(f"\n## {heading}\n")
        md.append(f"*{note}*\n")
        for l in levers:
            for s in l["signals"]:
                md.append(f"- **{l['company']}** ({s.get('date','?')}) - {s['summary']} "
                          f"[source]({s.get('url','')})")
                md.append(f"  - {s['action']}")
        md.append("")

    if levers:
        md.append("\n## Ranked leads\n")
    if not companies:
        md.append("**No new company leads this week.** No source produced a named "
                  "company with a buying signal. The market levers above are real and "
                  "worth acting on, but there is nobody new to call from this run. "
                  "That is the honest result rather than a padded list.\n")

    for l in companies:
        fit = l.get("company_type", "")
        fit_txt = f" _[{fit}]_" if fit and fit != "unknown" else ""
        md.append(f"\n## {TIER_EMOJI[l['tier']]} {l['company']}{fit_txt} - "
                  f"{_score_text(l)}{_novelty_tag(l)}")

        if l.get("novelty") == "UPDATED":
            new_keys = {id(s) for s in l.get("new_signals", [])}
            drift = _drift(l)
            md.append(f"*Reported before - {l.get('times_seen','?')} times since "
                      f"{l.get('first_seen','?')}{', ' + drift if drift else ''}. "
                      f"New this week: "
                      + "; ".join(s.get("signal_type", "?") for s in l.get("new_signals", []))
                      + ".*")
        else:
            new_keys = set()

        for s in l["signals"]:
            flag = " **NEW**" if id(s) in new_keys else ""
            md.append(f"- **{s['signal_type']}**{flag} ({s.get('region','?')}, {s.get('date','?')}, "
                      f"{s['points']} pts): {s['summary']} [source]({s.get('url','')})")
            md.append(f"  - Next step: {s['action']}")

        for r in l.get("restated", []):
            md.append(f"  - *Note: newer article about the {r['signal_type']} first reported "
                      f"{r['first_reported']}, not a new development.*")

    # ------------------------------------------------- previously reported
    if open_items:
        md.append(f"\n---\n\n## {OPEN_HEADING}\n")
        md.append(f"*{OPEN_NOTE}*\n")
        for l in open_items:
            fit = l.get("company_type", "")
            fit_txt = f" _[{fit}]_" if fit and fit != "unknown" else ""
            md.append(f"\n**{l['company']}**{fit_txt} - {_score_text(l)} - {_open_line(l)}")
            for s in l["signals"]:
                md.append(f"- {s['signal_type']} ({s.get('date','?')}): {s['summary'][:180]}"
                          f"{'...' if len(s['summary']) > 180 else ''} "
                          f"[source]({s.get('url','')})")
        md.append("")

    if context:
        md.append(f"\n---\n\n## {CONTEXT_HEADING}\n")
        md.append(f"*{CONTEXT_NOTE}*\n")
        for l in context:
            for s in l["signals"]:
                md.append(f"- **{l['company']}** ({s.get('date','?')}) - {s['summary']} "
                          f"[source]({s.get('url','')})")
        md.append("")

    if screened:
        md.append(f"\n---\n\n## {SCREENED_HEADING}\n")
        md.append(f"*{SCREENED_NOTE}*\n")
        for l in screened:
            s = l["signals"][0]
            md.append(f"- **{l['company']}** ({s.get('date','?')}) - {s['summary']} "
                      f"[source]({s.get('url','')})")
            if l.get("screened_why"):
                md.append(f"  - *{l['screened_why']}*")
        md.append("")

    if levers:
        md.append("\n---\n**Market levers, for the record:** " + " · ".join(
            f"{l['company']} ({l['score']})" for l in levers))

    md.append("\n---\n*Auto-generated by Signal Radar. Verify every signal before outreach.*")
    md_path = out / f"{today}-{slug}signal-report.md"
    md_path.write_text("\n".join(md), encoding="utf-8")

    # -------------------------------------------------------------------- HTML
    lever_html = ""
    if levers:
        items = []
        for l in levers:
            for s in l["signals"]:
                items.append(
                    f"<li><b>{html.escape(l['company'])}</b> "
                    f"<span class='dt'>({html.escape(str(s.get('date','?')))})</span><br>"
                    f"{html.escape(s['summary'])} "
                    f"<a href='{html.escape(s.get('url',''))}'>source</a></li>")
        lever_html = (f"<div class='lever'><b>{html.escape(heading)}</b>"
                      f"<p class='note'>{html.escape(note)}</p>"
                      f"<ul>{''.join(items)}</ul></div>")

    rows = []
    for l in companies:
        new_keys = ({id(s) for s in l.get("new_signals", [])}
                    if l.get("novelty") == "UPDATED" else set())
        parts = []
        for s in l["signals"]:
            flag = ("<span class='badge new'>NEW</span> " if id(s) in new_keys else "")
            parts.append(
                f"{flag}<b>{html.escape(s['signal_type'])}</b> "
                f"({html.escape(str(s.get('region','?')))}, "
                f"{html.escape(str(s.get('date','?')))}) - {html.escape(s['summary'])} "
                f"<a href='{html.escape(s.get('url',''))}'>src</a><br>"
                f"<i>{html.escape(s['action'])}</i>")
        for r in l.get("restated", []):
            parts.append(f"<span class='note'>Newer article about the "
                         f"{html.escape(str(r['signal_type']))} first reported "
                         f"{html.escape(str(r['first_reported']))} - not a new development.</span>")
        sig_html = "<br>".join(parts)

        fit = l.get("company_type", "")
        fit_html = (f"<br><span style='color:#777;font-size:12px'>{html.escape(fit)}</span>"
                    if fit and fit != "unknown" else "")
        nov = ""
        if l.get("novelty") == "UPDATED":
            drift = _drift(l)
            nov = (f"<br><span class='badge upd'>UPDATED</span>"
                   f"<span style='color:#777;font-size:12px'> {l.get('times_seen','?')}x since "
                   f"{html.escape(str(l.get('first_seen','?')))}"
                   f"{', ' + html.escape(drift) if drift else ''}</span>")
        rows.append(f"<tr><td style='color:{TIER_COLOR[l['tier']]};font-weight:bold'>{l['tier']}</td>"
                    f"<td><b>{html.escape(l['company'])}</b>{fit_html}{nov}</td>"
                    f"<td>{html.escape(_score_text(l))}</td><td>{sig_html}</td></tr>")

    empty_html = ""
    if not companies:
        empty_html = ("<div class='lever' style='background:#fff8f8'>"
                      "<b>No new company leads this week.</b><p class='note'>No source "
                      "produced a named company with a buying signal. The market levers "
                      "above are real and worth acting on, but there is nobody new to "
                      "call from this run. Shown as empty rather than padded.</p></div>")

    screened_html = ""
    if screened:
        srows = []
        for l in screened:
            s = l["signals"][0]
            srows.append(
                f"<tr><td><b>{html.escape(l['company'])}</b><br>"
                f"<span style='color:#999;font-size:11px'>"
                f"{html.escape(str(l.get('company_type','')))}</span></td>"
                f"<td>{html.escape(str(s.get('date','?')))}</td>"
                f"<td>{html.escape(s['summary'][:260])} "
                f"<a href='{html.escape(s.get('url',''))}'>src</a>"
                f"<br><span style='color:#b01513;font-size:11px'>"
                f"{html.escape(str(l.get('screened_why','')))}</span></td></tr>")
        screened_html = (
            f"<h2 id='screened'>{html.escape(SCREENED_HEADING)}</h2>"
            f"<p class='note'>{html.escape(SCREENED_NOTE)}</p>"
            f"<table class='open'><tr><th>Company</th><th>Date</th>"
            f"<th>What it is, and why it was screened</th></tr>"
            f"{''.join(srows)}</table>")

    context_html = ""
    if context:
        crows = []
        for l in context:
            for s in l["signals"]:
                crows.append(
                    f"<tr><td><b>{html.escape(l['company'])}</b><br>"
                    f"<span style='color:#999;font-size:11px'>"
                    f"{html.escape(str(l.get('company_type','')))}</span></td>"
                    f"<td>{html.escape(str(s.get('date','?')))}</td>"
                    f"<td>{html.escape(s['summary'])} "
                    f"<a href='{html.escape(s.get('url',''))}'>src</a></td></tr>")
        context_html = (
            f"<h2 id='context'>{html.escape(CONTEXT_HEADING)}</h2>"
            f"<p class='note'>{html.escape(CONTEXT_NOTE)}</p>"
            f"<table class='open'><tr><th>Item</th><th>Date</th><th>What it says</th></tr>"
            f"{''.join(crows)}</table>")

    open_html = ""
    if open_items:
        orows = []
        for l in open_items:
            sigs = "<br>".join(
                f"{html.escape(s['signal_type'])} "
                f"({html.escape(str(s.get('date','?')))}) - {html.escape(s['summary'][:180])}"
                f"{'...' if len(s['summary']) > 180 else ''} "
                f"<a href='{html.escape(s.get('url',''))}'>src</a>"
                for s in l["signals"])
            orows.append(
                f"<tr><td><b>{html.escape(l['company'])}</b></td>"
                f"<td>{html.escape(_score_text(l))}</td>"
                f"<td>{html.escape(_open_line(l))}</td><td>{sigs}</td></tr>")
        open_html = (
            f"<h2 id='open'>{html.escape(OPEN_HEADING)}</h2>"
            f"<p class='note'>{html.escape(OPEN_NOTE)}</p>"
            f"<table class='open'><tr><th>Company</th><th>Score</th><th>Status</th>"
            f"<th>Signals already reported</th></tr>{''.join(orows)}</table>")

    lever_footer = ""
    if levers:
        lever_footer = ("<p class='note'><b>Market levers, for the record:</b> " + " &middot; ".join(
            f"{html.escape(l['company'])} ({l['score']})" for l in levers) + "</p>")

    html_doc = f"""<!doctype html><meta charset="utf-8"><title>{label}Signal Report {today}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#222}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ddd;padding:8px;vertical-align:top;font-size:14px}}
th{{background:#b01513;color:#fff;text-align:left}}h1{{color:#b01513}}h2{{color:#b01513;font-size:18px;margin-top:28px}}
.lever{{background:#fdf5f4;border:1px solid #e3d9d8;padding:14px 18px;margin:18px 0;border-radius:6px}}
.lever ul{{margin:10px 0 0;padding-left:20px}}.lever li{{margin-bottom:10px;font-size:14px}}
.note{{color:#666;font-size:13px;margin:6px 0}}.dt{{color:#999;font-size:12px}}
.badge{{display:inline-block;font-size:10px;font-weight:bold;padding:1px 5px;border-radius:3px;
color:#fff;vertical-align:middle}}.badge.new{{background:#b01513}}.badge.upd{{background:#c77b00}}
table.open th{{background:#777}}table.open td{{font-size:13px;color:#555}}
h2#open{{margin-top:38px;border-top:2px solid #eee;padding-top:20px}}</style>
<h1>{label}Weekly Signal Report - {today}</h1>
<p>{html.escape(headline.strip())}</p>
{lever_html}
{'<h2>Ranked leads</h2>' if levers else ''}
{empty_html}
{'<table><tr><th>Tier</th><th>Company</th><th>Score</th><th>Signals &amp; next steps</th></tr>' + ''.join(rows) + '</table>' if rows else ''}
{open_html}
{screened_html}
{context_html}
{lever_footer}
<p><i>Auto-generated by Signal Radar. Verify every signal before outreach.</i></p>"""
    html_path = out / f"{today}-{slug}signal-report.html"
    html_path.write_text(html_doc, encoding="utf-8")
    # ------------------------------------------------------------------- JSON
    # The single source of truth for anything that renders this run downstream -
    # the Word builder, and the HTML console when it lands. The Word builder used
    # to re-implement the scoring formula in JavaScript and had already drifted:
    # it carried no company_fit, so it still showed Vantage Hardware as a HOT
    # lead at 30.0 after the multiplier had demoted it to MONITOR at 10.5. Two
    # implementations of one formula is one too many.
    payload = {
        "run_date": today,
        "market": market or "CA",
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "counts": {
            "ranked": len(companies),
            "new": sum(1 for l in companies if l.get("novelty") == "NEW"),
            "updated": sum(1 for l in companies if l.get("novelty") == "UPDATED"),
            "open": len(open_items),
            "context": len(context),
            "screened": len(screened),
            "levers": len(levers),
            "signals": n_sig,
        },
        "headline": headline.strip(),
        "lever_heading": heading,
        "lever_note": note,
        "open_heading": OPEN_HEADING,
        "open_note": OPEN_NOTE,
        "levers": levers,
        "ranked": companies,
        "open_items": [{**l, "status_line": _open_line(l)} for l in open_items],
        "context": context,
        "context_heading": CONTEXT_HEADING,
        "context_note": CONTEXT_NOTE,
        "screened": screened,
        "screened_heading": SCREENED_HEADING,
        "screened_note": SCREENED_NOTE,
    }
    json_path = out / f"{today}-{slug}leads.json"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str),
                         encoding="utf-8")

    extras = []
    if levers:
        extras.append(f"{len(levers)} market levers separated")
    if open_items:
        extras.append(f"{len(open_items)} moved to '{OPEN_HEADING}'")
    if context:
        extras.append(f"{len(context)} non-companies moved out of the ranking")
    if screened:
        extras.append(f"{len(screened)} screened out as the wrong machine family")
    print(f"report: {md_path} and {html_path}"
          + (f"  ({'; '.join(extras)})" if extras else ""))
    print(f"        {json_path}  (source of truth for the Word build)")
    return md_path, html_path
