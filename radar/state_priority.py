"""
US state priority model.

Answers: which states deserve sales attention first, and why?

This is a TERRITORY TARGETING model, not a lead model. It says where to point
the radar and where to spend travel and demo budget. It does not name companies.

The following scores illustrate territory prioritization. Validate the market
inputs independently before using the model to allocate sales resources.

Run:  python3 -m radar.state_priority
      python3 -m radar.state_priority --csv reports/us-state-priority.csv
"""

from __future__ import annotations
import argparse
import csv
import pathlib

# -----------------------------------------------------------------------------
# WEIGHTS - what matters and how much
# -----------------------------------------------------------------------------
# Growth is weighted close to market size on purpose. A large static market is
# already covered by incumbents; a growing one is where machines get bought.
WEIGHTS = {
    "market":     0.30,   # furniture production value - how much is made there
    "growth":     0.25,   # momentum - where capacity is being added
    "reshoring":  0.20,   # the structural US driver
    "incentives": 0.15,   # is there public money to buy equipment
    "proximity":  0.10,   # illustrative regional service proximity (demo, service, travel)
}

# -----------------------------------------------------------------------------
# STATE DATA
# -----------------------------------------------------------------------------
# market     0-10  furniture production value (CA $7.4B = 10, scaled down)
# growth     0-10  production growth since 2019 + YoY momentum vs 2024
# reshoring  0-10  reshoring project activity 2010-Q1 2026 and 2025
# incentives 0-10  state incentive generosity for manufacturing capex
# proximity  0-10  illustrative service proximity for the example deployment
#
# SOURCES
#  Production value 2025: CA $7.4B, IN $7.1B, NC $7.0B, MI $5.8B, TX $5.0B
#  Growth since 2019:     IN +$1.7B, NC +$1.5B, WI +$1.3B; PA below 2019 level
#  YoY momentum vs 2024:  MI +6.5%, IN +5.7%
#  Reshoring rankings:    TX #1, NC #2 on both the 2025 and 2010-Q1 2026 lists
#  Incentives:            GA, OH, IN, TX cited as structuring the most generous
#                         packages; Southeast (GA/TN/NC/SC/AL) lower-cost labour,
#                         strong tax incentives, rising technician training
#  NC concentration:      ~4x the national average for furniture manufacturing
# -----------------------------------------------------------------------------
STATES = [
    # code  name              market growth reshoring incentives proximity  note
    ("NC", "North Carolina",     9,    9,      10,        8,        10,
     "Illustrative high production, growth, reshoring and regional service proximity."),
    ("IN", "Indiana",            9,   10,       7,        9,         5,
     "$7.1B - second largest market. LARGEST growth in the country (+$1.7B since 2019, +5.7% YoY). Generous incentives. Amish cabinet belt."),
    ("TX", "Texas",              7,    8,      10,        9,         5,
     "Reshoring #1 on both measures. +18,271 manufacturing jobs YoY. Enterprise Fund and JETI property tax reductions. $5.0B and rising."),
    ("GA", "Georgia",            6,    8,       8,       10,         9,
     "Illustrative strong incentives and regional manufacturing activity."),
    ("MI", "Michigan",           8,   10,       6,        6,         5,
     "$5.8B and the strongest YoY momentum in the country at +6.5%. Great Lakes cluster with office furniture concentration."),
    ("OH", "Ohio",               7,    6,       8,        9,         6,
     "Large facility count, generous incentives (Enterprise Zone abatements up to 15 years, workforce training grants). Midwest cluster."),
    ("CA", "California",        10,    5,       4,        4,         2,
     "Largest market at $7.4B - but high operating cost, heavy regulation, weakest reshoring pull, and furthest to serve."),
    ("WI", "Wisconsin",          6,    9,       5,        6,         4,
     "+$1.3B growth since 2019, third highest in the country. Punches above its weight in specialty production."),
    ("SC", "South Carolina",     5,    7,       8,        8,        10,
     "Illustrative strong regional manufacturing activity and service proximity."),
    ("TN", "Tennessee",          5,    7,       8,        8,         9,
     "Southeast cluster, strong incentives, reshoring destination. Custom millwork operations locating here."),
    ("PA", "Pennsylvania",       7,    3,       5,        6,         7,
     "Illustrative established cabinet-manufacturing cluster with limited growth."),
    ("FL", "Florida",            6,    7,       5,        6,         8,
     "Population and construction growth driving cabinet demand. Weaker on heavy manufacturing."),
    ("AL", "Alabama",            4,    6,       8,        8,         9,
     "Southeast cluster, aggressive incentives, reshoring destination."),
    ("VA", "Virginia",           4,    5,       6,        6,         9,
     "Illustrative strong service proximity and moderate manufacturing base."),
    ("KY", "Kentucky",           4,    5,       7,        7,         8,
     "Illustrative regional manufacturing and reshoring activity."),
    ("MS", "Mississippi",        4,    5,       7,        7,         8,
     "Upholstered furniture cluster, low cost, southeast incentives."),
    ("IL", "Illinois",           5,    4,       5,        5,         5,
     "Large facility count but weaker growth and incentive environment."),
    ("MN", "Minnesota",          4,    5,       5,        5,         3,
     "Moderate cabinet and millwork base."),
    ("NY", "New York",           5,    4,       4,        5,         6,
     "Architectural millwork demand concentrated around NYC; manufacturing base smaller."),
    ("MO", "Missouri",           4,    5,       6,        6,         6,
     "Central logistics position, moderate base."),
    ("WA", "Washington",         4,    5,       4,        5,         2,
     "Illustrative millwork and cabinet base with limited service proximity."),
    ("OR", "Oregon",             3,    5,       4,        5,         2,
     "Wood products heritage, smaller secondary manufacturing."),
    ("AZ", "Arizona",            3,    6,       5,        6,         3,
     "Construction-driven cabinet demand, growing."),
    ("UT", "Utah",               3,    6,       5,        6,         3,
     "Fast-growing construction market."),
    ("IA", "Iowa",               3,    5,       5,        6,         4,
     "Cabinet manufacturing presence, moderate."),
    ("AR", "Arkansas",           3,    5,       6,        7,         7,
     "Low cost, southeast-adjacent, moderate base."),
]


def score_states():
    rows = []
    for code, name, mk, gr, rs, inc, prox, note in STATES:
        raw = (mk * WEIGHTS["market"] + gr * WEIGHTS["growth"]
               + rs * WEIGHTS["reshoring"] + inc * WEIGHTS["incentives"]
               + prox * WEIGHTS["proximity"])
        rows.append({
            "rank": 0,
            "state": code,
            "name": name,
            "score": round(raw, 3),
            # one decimal so genuine ties (e.g. PA and VA both 54.5) stay visible
            # instead of being split arbitrarily by float rounding
            "score_100": round(raw * 10, 1),
            "market": mk, "growth": gr, "reshoring": rs,
            "incentives": inc, "proximity": prox,
            "note": note,
        })
    rows.sort(key=lambda r: -r["score"])
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def tier(rank):
    if rank <= 4:
        return "TIER 1 - lead here"
    if rank <= 10:
        return "TIER 2 - active coverage"
    if rank <= 16:
        return "TIER 3 - opportunistic"
    return "TIER 4 - inbound only"


def suggested_region_boosts(rows):
    """Map the model onto config-us.yaml territory boosts (0.70 - 1.00)."""
    hi, lo = rows[0]["score"], rows[-1]["score"]
    out = {}
    for r in rows:
        norm = (r["score"] - lo) / (hi - lo) if hi > lo else 1.0
        out[r["state"]] = round(0.78 + norm * 0.22, 2)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="also write a CSV to this path")
    ap.add_argument("--boosts", action="store_true",
                    help="print suggested config-us.yaml region boosts")
    args = ap.parse_args()

    rows = score_states()
    print(f"{'#':>3}  {'ST':<3} {'STATE':<16}{'SCORE':>6}  {'MKT':>4}{'GRW':>4}{'RSH':>4}{'INC':>4}{'PRX':>4}   TIER")
    print("-" * 96)
    for r in rows:
        print(f"{r['rank']:>3}  {r['state']:<3} {r['name']:<16}{r['score_100']:>6.1f}  "
              f"{r['market']:>4}{r['growth']:>4}{r['reshoring']:>4}"
              f"{r['incentives']:>4}{r['proximity']:>4}   {tier(r['rank'])}")

    print(f"\nWeights: " + ", ".join(f"{k} {int(v*100)}%" for k, v in WEIGHTS.items()))

    if args.csv:
        p = pathlib.Path(args.csv)
        p.parent.mkdir(exist_ok=True, parents=True)
        with p.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=[
                "rank", "state", "name", "score_100", "market", "growth",
                "reshoring", "incentives", "proximity", "note"])
            w.writeheader()
            for r in rows:
                w.writerow({k: r[k] for k in w.fieldnames})
        print(f"\ncsv: {p}")

    if args.boosts:
        print("\n# suggested config-us.yaml regions.boosts")
        for st, b in sorted(suggested_region_boosts(rows).items(),
                            key=lambda x: -x[1]):
            print(f'    "{st}": {b}')


if __name__ == "__main__":
    main()
