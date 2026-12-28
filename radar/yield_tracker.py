"""
Per-source yield tracking and auto-retirement (M4, M6).

Why
---
A source database that only grows gets slower and worse. Discovery will keep
finding candidates, the approved list will keep expanding, and the search budget
will not. Without a feedback loop the budget ends up spent on sources that have
never produced anything, which is how the first US run put four Indeed hiring
queries ahead of USAspending.

So every run records what each source actually produced, and that record drives
ordering on the next run. Sources earn their place in the budget instead of
holding it by alphabetical accident.

What it records, per source
---------------------------
    runs         times this source has been queried
    signals      validated signals attributed to it
    last_signal  date of the most recent one
    dry_streak   consecutive runs queried with nothing to show

Auto-retirement
---------------
A source with zero signals across `retire_after_dry_runs` consecutive runs
(default 12) is moved to status: retired and stops consuming budget. It is not
deleted - the record stays, so a retirement can be read and reversed.

Two guards on that, both deliberate:

  - Tier C sources are queried monthly, so 12 dry runs is a year. They are
    exempted from auto-retirement entirely; judge them by hand.
  - A source that has EVER produced a signal is never auto-retired. A funding
    body that awards twice a year is doing its job. Silence from something that
    has delivered is a different thing from silence from something that never has.
"""
import datetime, pathlib

import yaml

DEFAULT_REGISTRY = "sources/registry.yaml"
RETIRE_AFTER_DRY_RUNS = 12
BANNER_SPLIT = "# =============================================================================\n"


def _split_banner(raw):
    """Keep the hand-written header comment when rewriting the YAML."""
    parts = raw.split(BANNER_SPLIT)
    if len(parts) >= 3:
        return BANNER_SPLIT + parts[1] + BANNER_SPLIT, BANNER_SPLIT.join(parts[2:])
    return "", raw


def save(registry, path=None):
    """Write the registry back, preserving the header comment."""
    p = pathlib.Path(path or registry.get("_path") or DEFAULT_REGISTRY)
    banner, _ = _split_banner(p.read_text(encoding="utf-8")) if p.exists() else ("", "")
    out = {k: v for k, v in registry.items() if not k.startswith("_")}
    p.write_text(banner + yaml.safe_dump(out, sort_keys=False, allow_unicode=True,
                                         width=88, default_flow_style=False),
                 encoding="utf-8")
    return p


def record(registry, queried_sources, signals, run_date, path=None,
           retire_after=RETIRE_AFTER_DRY_RUNS, apply_retirement=True):
    """
    Credit each queried source with what it produced, then retire the dead ones.

    Attribution uses the `source_id` the collector asks the model to stamp on
    every signal, falling back to a domain match when that is missing - the model
    does sometimes omit it, and dropping those would understate real sources.

    Returns the number of source records changed.
    """
    by_id = {s["id"]: s for s in registry["sources"]}
    by_domain = {}
    for s in registry["sources"]:
        if s.get("domain"):
            by_domain.setdefault(s["domain"], s["id"])

    credited = {}
    for sig in (signals or []):
        sid = sig.get("source_id")
        if sid not in by_id:
            sid = None
            url = str(sig.get("url") or "").lower()
            for dom, cand in by_domain.items():
                if dom and dom in url:
                    sid = cand
                    break
        if sid:
            credited[sid] = credited.get(sid, 0) + 1

    changed = 0
    queried_ids = {s["id"] for s in queried_sources}
    for sid in sorted(queried_ids):
        src = by_id.get(sid)
        if src is None:
            continue
        y = src.setdefault("yield", {"runs": 0, "signals": 0, "last_signal": None})
        y["runs"] = int(y.get("runs") or 0) + 1
        got = credited.get(sid, 0)
        if got:
            y["signals"] = int(y.get("signals") or 0) + got
            y["last_signal"] = str(run_date)
            y["dry_streak"] = 0
        else:
            y["dry_streak"] = int(y.get("dry_streak") or 0) + 1
        changed += 1

    if apply_retirement:
        for src in registry["sources"]:
            if src.get("status") != "approved":
                continue
            if src.get("tier") == "C":
                continue                       # monthly: 12 dry runs is a year
            y = src.get("yield") or {}
            if int(y.get("signals") or 0) > 0:
                continue                       # has delivered before; keep it
            if int(y.get("dry_streak") or 0) >= retire_after:
                src["status"] = "retired"
                src["retired_on"] = str(run_date)
                src["retired_why"] = (f"auto: {y.get('dry_streak')} consecutive runs "
                                      f"queried with no validated signal")
                changed += 1

    save(registry, path)
    return changed


def report(registry):
    """Yield table, worst first - what to prune or promote."""
    rows = []
    for s in registry["sources"]:
        y = s.get("yield") or {}
        runs = int(y.get("runs") or 0)
        sigs = int(y.get("signals") or 0)
        rows.append({
            "id": s["id"], "name": s["name"], "status": s.get("status"),
            "tier": s.get("tier"), "access": s.get("access"),
            "rank": s.get("rank", 50), "runs": runs, "signals": sigs,
            "rate": (sigs / runs) if runs else None,
            "dry": int(y.get("dry_streak") or 0),
            "last": y.get("last_signal"),
        })
    rows.sort(key=lambda r: (r["rate"] if r["rate"] is not None else -1, -r["dry"]))
    return rows


def render_report(registry):
    rows = report(registry)
    live = [r for r in rows if r["status"] == "approved"]
    never = [r for r in live if r["runs"] == 0]
    dry = [r for r in live if r["runs"] > 0 and r["signals"] == 0]
    good = [r for r in live if r["signals"] > 0]

    out = [f"{len(rows)} sources: {len(good)} producing, {len(dry)} queried but dry, "
           f"{len(never)} never queried, "
           f"{sum(1 for r in rows if r['status'] == 'retired')} retired", ""]
    if good:
        out.append(f"{'PRODUCING':<46}{'RATE':>7}{'SIGS':>6}{'RUNS':>6}  LAST")
        out.append("-" * 78)
        for r in sorted(good, key=lambda x: -x["rate"]):
            out.append(f"{r['name'][:45]:<46}{r['rate']:>7.2f}{r['signals']:>6}"
                       f"{r['runs']:>6}  {r['last'] or '-'}")
    if dry:
        out += ["", f"{'QUERIED, NOTHING YET':<46}{'DRY':>7}{'TIER':>6}  "
                    f"retires at {RETIRE_AFTER_DRY_RUNS} dry runs (tier C exempt)"]
        out.append("-" * 78)
        for r in sorted(dry, key=lambda x: -x["dry"]):
            flag = "  <- exempt (monthly)" if r["tier"] == "C" else ""
            out.append(f"{r['name'][:45]:<46}{r['dry']:>7}{r['tier']:>6}{flag}")
    if never:
        out += ["", f"{len(never)} approved sources never queried yet "
                    f"(below the budget cut so far):"]
        for r in never[:15]:
            out.append(f"    {r['name'][:56]:<58} rank {r['rank']}  tier {r['tier']}")
        if len(never) > 15:
            out.append(f"    ... and {len(never) - 15} more")
    return "\n".join(out)
