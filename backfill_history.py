#!/usr/bin/env python3
"""
Build data/history.json from every saved signals file, oldest first.

Without this the first run under novelty detection would classify everything as
NEW - including one cabinet maker, which has been reported five times. The ledger has
to know what the radar already found before it can tell you what is new.

Replays, per market, in date order:
    data/signals-YYYY-MM-DD.json        -> CA
    data/signals-YYYY-MM-DD-us.json     -> US
    data/signals-YYYY-MM-DD-nc.json     -> NC

Scores are recomputed with the CURRENT config, and tier entries from this replay
are stamped `backfilled: true`. That matters: Canadian signal files before
2026-09-23 carry no `company_type`, so they fall to the `unknown` multiplier of
0.70 and their replayed scores sit below what was actually reported at the time.
Appearance counts, signal identity and first-seen dates - everything novelty
detection depends on - are unaffected.

    python3 backfill_history.py            # replay, then show the ledger
    python3 backfill_history.py --reset    # delete the ledger and rebuild
"""
import argparse, json, pathlib, re, sys, yaml

from radar.score import score
from radar.history import classify, load, save, LEDGER_DEFAULT

CONFIGS = {"CA": "config.yaml", "US": "config-us.yaml", "NC": "config-nc.yaml"}


def discover():
    """Return [(run_date, market, path)] sorted oldest first."""
    runs = []
    for p in sorted(pathlib.Path("data").glob("signals-*.json")):
        m = re.match(r"signals-(\d{4}-\d{2}-\d{2})(?:-(us|nc))?$", p.stem)
        if not m:
            continue
        runs.append((m.group(1), (m.group(2) or "ca").upper(), p))
    return sorted(runs, key=lambda r: (r[0], r[1]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete the ledger first")
    ap.add_argument("--ledger", default=LEDGER_DEFAULT)
    args = ap.parse_args()

    if args.reset:
        p = pathlib.Path(args.ledger)
        if p.exists():
            # overwrite rather than unlink - the outputs folder is a mounted share
            # and delete is not always permitted there, but truncate always is
            p.write_text('{"version": 1, "markets": {}}', encoding="utf-8")
            print(f"emptied {p}")

    cfgs = {}
    for mkt, name in CONFIGS.items():
        if pathlib.Path(name).exists():
            cfgs[mkt] = yaml.safe_load(open(name, encoding="utf-8"))

    runs = discover()
    if not runs:
        print("no signals files found in data/")
        return 1

    print(f"replaying {len(runs)} runs\n")
    print(f"{'DATE':<12}{'MKT':<5}{'NEW':>5}{'UPD':>5}{'OPEN':>6}   repeats held back")
    print("-" * 78)

    import datetime
    for run_date, mkt, path in runs:
        cfg = cfgs.get(mkt)
        if cfg is None:
            print(f"{run_date:<12}{mkt:<5}  no config for this market - skipped")
            continue
        signals = json.load(open(path, encoding="utf-8"))
        leads = score(signals, cfg, today=datetime.date.fromisoformat(run_date))
        fresh, open_items = classify(leads, cfg=cfg, market=mkt, run_date=run_date,
                                     ledger_path=args.ledger, record=True)
        n_new = sum(1 for l in fresh if l["novelty"] == "NEW")
        n_upd = sum(1 for l in fresh if l["novelty"] == "UPDATED")
        held = ", ".join(l["company"].split("(")[0].strip()[:22] for l in open_items)
        print(f"{run_date:<12}{mkt:<5}{n_new:>5}{n_upd:>5}{len(open_items):>6}   {held}")

    # stamp replayed tier entries so the history view can tell them apart
    ledger = load(args.ledger)
    for book in ledger["markets"].values():
        for rec in book["companies"].values():
            for t in rec.get("tiers", []):
                t.setdefault("backfilled", True)
    save(ledger, args.ledger)

    print()
    for mkt, book in sorted(ledger["markets"].items()):
        comps = book["companies"]
        repeat = {k: v for k, v in comps.items() if len(v.get("appearances", [])) > 1}
        print(f"{mkt}: {len(comps)} companies on file, {len(repeat)} seen in more than one run")
        for k, v in sorted(repeat.items(), key=lambda kv: -len(kv[1]["appearances"])):
            print(f"    {v['display_name'][:46]:<46} {len(v['appearances'])}x  "
                  f"{v['first_seen']} -> {v['last_seen']}")
    print(f"\nledger: {args.ledger}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
