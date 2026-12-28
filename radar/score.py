"""
Score signals and group them into ranked leads.

Per-signal points:
    weight x recency x region boost x company-fit

Company score, two methods (set scoring.method in the config):
    "sum"          strongest + every other signal at full weight   (Canada, legacy)
    "diminishing"  strongest + every other signal at half weight   (US, default for new markets)

Both then add a multi-signal bonus when a company shows 2+ distinct signal types.

Why "diminishing" exists
------------------------
A straight sum is unbounded, so any company with two signals automatically
clears the HOT threshold regardless of how weak either signal is. In the
2026-09-14 Canadian run this put a hardware distributor (two loosely relevant
events in one week) above a cabinet maker whose GM had publicly said they were
accelerating equipment purchases. Diminishing returns plus the company-fit
multiplier address the two halves of that failure.

The config is backwards compatible: a config with no `scoring` block and no
`company_fit` block behaves exactly as before.
"""
import datetime
from collections import defaultdict

from .process_fit import classify as _process_fit


def _recency_mult(date_str, decay, today=None):
    today = today or datetime.date.today()
    try:
        d = datetime.date.fromisoformat(str(date_str)[:10])
        age = max(0, (today - d).days)
    except ValueError:
        age = 30
    for days in sorted(int(k) for k in decay):
        if age <= days:
            return float(decay.get(days, decay.get(str(days), 0.3)))
    return 0.3


def _tier_for(total, cfg):
    t = cfg["tiers"]
    return "HOT" if total >= t["hot"] else "WATCH" if total >= t["watch"] else "MONITOR"


def score(signals, cfg, today=None):
    weights = cfg["signal_weights"]
    boosts = cfg["regions"]["boosts"]
    decay = {int(k): float(v) for k, v in cfg["recency_decay"].items()}
    actions = cfg.get("suggested_actions", {})
    fits = cfg.get("company_fit", {})

    scoring = cfg.get("scoring", {}) or {}
    method = scoring.get("method", "sum")
    secondary = float(scoring.get("secondary_weight", 1.0))
    bonus = float(scoring.get("multi_signal_bonus", cfg.get("multi_signal_bonus", 10)))
    display_max = float(scoring.get("display_max", 0) or 0)

    default_boost = boosts.get("US", boosts.get("CA", 0.8))

    by_company = defaultdict(list)
    for s in signals:
        by_company[s.get("company", "Unknown")].append(s)

    leads = []
    for company, items in by_company.items():
        details = []
        for s in items:
            w = weights.get(s.get("signal_type", "other"), weights.get("other", 5))
            r = _recency_mult(s.get("date", ""), decay, today)
            b = boosts.get(s.get("region", ""), default_boost)
            f = fits.get(s.get("company_type", "unknown"), 1.0) if fits else 1.0
            # company_fit asks what the business IS; process_fit asks what it
            # MAKES. Both are needed: a pulp mill and a cabinet shop are both
            # `manufacturer` at 1.0, and only one of them buys a beam saw.
            pf, pf_why = _process_fit(s, cfg)
            pts = round(w * r * b * f * pf, 1)
            details.append({
                **s,
                "points": pts,
                "fit_multiplier": f,
                "process_fit": pf,
                "process_fit_why": pf_why,
                "action": actions.get(s.get("signal_type"), actions.get("other", "Review manually.")),
            })

        details.sort(key=lambda d: -d["points"])
        pts_list = [d["points"] for d in details]

        if not pts_list:
            total = 0.0
        elif method == "diminishing":
            total = pts_list[0] + secondary * sum(pts_list[1:])
        else:
            total = sum(pts_list)

        distinct = len({d.get("signal_type") for d in details})
        if distinct >= 2:
            total += bonus

        total = round(total, 1)
        lead = {
            "company": company,
            "score": total,
            "tier": _tier_for(total, cfg),
            "company_type": details[0].get("company_type", "unknown") if details else "unknown",
            "signals": details,
        }
        if display_max > 0:
            lead["display_score"] = min(100, round(100 * total / display_max))
        leads.append(lead)

    leads.sort(key=lambda x: -x["score"])
    return leads
