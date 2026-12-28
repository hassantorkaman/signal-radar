#!/usr/bin/env python3
"""
Tests for novelty detection.

Run:  python3 tests/test_history.py

Every case here is taken from a real failure in the Canadian or US reports, not
invented. The UPDATED path in particular is not exercised by any saved run yet -
in eight replayed runs, zero companies came back with genuinely new news - so
without a test it would ship unverified.
"""
import datetime, json, pathlib, sys, tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from radar.history import classify, load, _norm, tier_drift, open_line

CFG = {
    "market": "CA",
    "signal_weights": {"expansion": 30, "grant_award": 26, "hiring_cnc": 20, "other": 5},
    "regions": {"boosts": {"ON": 1.0, "QC": 1.0, "BC": 0.9, "CA": 0.8}},
    "recency_decay": {7: 1.0, 30: 0.8, 90: 0.5, 9999: 0.3},
    "tiers": {"hot": 30, "watch": 15},
    "company_fit": {"cabinet_maker": 1.0, "distributor": 0.35, "unknown": 0.7},
    "history": {"enabled": True, "same_event_days": 14},
}

CFG_LEVERS = {**CFG, "market_levers": {"enabled": True,
                                       "signal_types": ["funding_program"]}}

PASS, FAIL = [], []


def check(name, got, want):
    (PASS if got == want else FAIL).append((name, got, want))
    print(f"  {'ok  ' if got == want else 'FAIL'} {name}"
          + ("" if got == want else f"   got {got!r}, want {want!r}"))


def run(signals, run_date, ledger_path, cfg=CFG):
    """Score and classify one run against a ledger on disk."""
    from radar.score import score
    leads = score(signals, cfg, today=datetime.date.fromisoformat(run_date))
    return classify(leads, cfg=cfg, market="CA", run_date=run_date,
                    ledger_path=ledger_path, record=True)


def sig(company, stype="expansion", date="2026-09-01", url=None, region="ON",
        ctype="cabinet_maker", summary="x"):
    return {"company": company, "signal_type": stype, "date": date, "region": region,
            "company_type": ctype, "summary": summary,
            "url": url or f"https://example.com/{company.lower().replace(' ', '-')}-{date}"}


def novelty(leads, company):
    for l in leads:
        if l["company"] == company:
            return l["novelty"]
    return None


def test_trading_names_in_either_order_are_one_company():
    """
    The ledger must not start a second file when the names swap places.

    Observed 2026-11-05: a status line read "reported 2 times, first
    2026-10-22" for a company the previous report had at "reported 3 times,
    first 2026-09-14". The count went DOWN and the first-seen date moved
    LATER, which an append-only ledger cannot do.

    Cause: _norm() keeps the part before the slash and drops the bracket, so
    "Northfield Cabinets / Northfield Millwork Ltd. (Rivertown, SK)" filed under
    "northfield cabinets" and "Northfield Millwork Ltd. (Northfield Cabinets)" filed
    under "northfield millwork".

    This is the one number the module exists to produce. A shop reported five
    times with nobody calling is the argument for the whole project; reporting
    it as twice is not.
    """
    print("\nOne company, names in either order, one ledger entry\n")
    import json
    import tempfile
    from radar.history import _keys, _looks_like_a_place
    led = pathlib.Path(tempfile.mkdtemp()) / "h.json"

    names = ["Northfield Cabinets / Northfield Millwork Ltd. (Rivertown, SK)",
             "Northfield Cabinets (Rivertown)",
             "Northfield Millwork Ltd. (Northfield Cabinets)",
             "Northfield Millwork Ltd. (Northfield Cabinets)"]
    seen = []
    for rd, name in zip(["2026-09-14", "2026-09-23", "2026-10-22", "2026-11-05"], names):
        lead = {"company": name, "company_type": "cabinet_maker", "tier": "WATCH",
                "score": 11.0,
                "signals": [{"company": name, "signal_type": "grant_award",
                             "date": "2026-09-02", "region": "SK", "summary": "s",
                             "url": "https://x.test/superior-1m"}]}
        fresh, openi = run([lead], rd, led)
        seen.append((fresh + openi)[0])

    check("appearance count only ever rises",
          [l.get("times_seen") for l in seen], [1, 2, 3, 4])
    check("first_seen never moves",
          {l.get("first_seen") for l in seen if l.get("first_seen")}, {"2026-09-14"})
    book = json.loads(led.read_text())["markets"]["CA"]["companies"]
    check("exactly one ledger entry", len(book), 1)


def test_a_bracketed_town_never_becomes_an_alias():
    """
    The dangerous half of the fix. Treating "(Rivertown)" as a trading name
    would merge every company in Rivertown into one entry - far worse than the
    bug it fixes, so the place test errs heavily towards "this is a place".
    """
    print("\nBracketed locations must never become company keys\n")
    from radar.history import _keys, _looks_like_a_place
    for place in ["Rivertown, SK", "London, ON", "Fairfield, CA", "Rivertown, BC",
                  "Baymouth, NB", "Rivertown", "Montreal",
                  "Fairfield, Brooke County, SC"]:
        check(f"place: {place}", _looks_like_a_place(place), True)
    check("a two-word trading name is NOT a place",
          _looks_like_a_place("Northfield Cabinets"), False)
    check("a town does not become a key",
          "rivertown" in _keys("Northfield Cabinets (Rivertown)"), False)
    check("two unrelated firms in one town stay separate",
          set(_keys("Acme Doors (Rivertown)")) & set(_keys("Beta Cabinets (Rivertown)")),
          set())


def main():
    tmp = pathlib.Path(tempfile.mkdtemp())

    # ---------------------------------------------------------------- 1. NEW
    print("\n1. A company never seen before is NEW")
    led = str(tmp / "a.json")
    fresh, openi = run([sig("Alpha Cabinets")], "2026-09-01", led)
    check("Alpha classified", novelty(fresh, "Alpha Cabinets"), "NEW")
    check("nothing held back", len(openi), 0)

    # ------------------------------------------------- 2. OPEN, identical URL
    print("\n2. Same company, same source URL, next week -> OPEN")
    # This is Northfield Panel: five runs, one June 24 groundbreaking, same URL each time.
    s = sig("Northfield Panel", date="2026-06-24", url="https://tradepress.example/northfield-20m-plant")
    led = str(tmp / "b.json")
    run([s], "2026-08-10", led)
    fresh, openi = run([dict(s)], "2026-08-17", led)
    check("dropped from ranking", len(fresh), 0)
    check("held back", [l["company"] for l in openi], ["Northfield Panel"])
    check("times_seen", openi[0]["times_seen"], 2)
    check("no fabricated drift", tier_drift(openi[0]), "")

    # ------------------------------------------------------ 3. UPDATED
    print("\n3. Same company plus a genuinely new signal -> UPDATED, stays in ranking")
    led = str(tmp / "c.json")
    old = sig("Beta Millwork", date="2026-08-01", url="https://x.com/beta-grant",
              stype="grant_award")
    run([old], "2026-08-10", led)
    new = sig("Beta Millwork", date="2026-09-20", url="https://x.com/beta-hiring",
              stype="hiring_cnc")
    fresh, openi = run([dict(old), new], "2026-09-21", led)
    check("stays in ranking", novelty(fresh, "Beta Millwork"), "UPDATED")
    check("not held back", len(openi), 0)
    lead = fresh[0]
    check("one new signal flagged", len(lead["new_signals"]), 1)
    check("the right one", lead["new_signals"][0]["signal_type"], "hiring_cnc")
    check("old signal not flagged",
          [s["signal_type"] for s in lead["new_signals"]], ["hiring_cnc"])

    # ------------------------------------- 4. restatement -> OPEN, not UPDATED
    print("\n4. Same event re-reported by another outlet -> OPEN, not new news")
    # Vantage Hardware: $15M Rivertown expansion via tradepress.example
    # dated Sept 3, then via tradejournal.example dated Sept 16. One project.
    led = str(tmp / "d.json")
    run([sig("Vantage Hardware", stype="expansion", date="2026-09-03", region="QC",
             ctype="distributor", url="https://tradepress.example/vantage-15m")], "2026-09-14", led)
    fresh, openi = run([sig("Vantage Hardware", stype="expansion", date="2026-09-16", region="QC",
                            ctype="distributor",
                            url="https://tradejournal.example/vantage-15m")], "2026-09-23", led)
    check("held back, not treated as new", [l["company"] for l in openi], ["Vantage Hardware"])
    check("ranking empty", len(fresh), 0)

    # ------------------------------ 5. outside the window -> genuine follow-on
    print("\n5. Same signal type well outside the window -> UPDATED")
    led = str(tmp / "e.json")
    run([sig("Gamma Co", stype="expansion", date="2026-05-01",
             url="https://a.com/gamma-may")], "2026-05-05", led)
    fresh, _ = run([sig("Gamma Co", stype="expansion", date="2026-09-20",
                        url="https://a.com/gamma-sept")], "2026-09-21", led)
    check("second expansion is new news", novelty(fresh, "Gamma Co"), "UPDATED")

    # ------------------------------------------------------- 6. idempotence
    print("\n6. Re-scoring a recorded run gives the identical answer")
    # The 2026-09-28 failure: Sept 23 signals re-scored to verify a config change,
    # written out as a new week, every company reading as a repeat of itself.
    led = str(tmp / "f.json")
    wk1 = [sig("Delta Cabinets", date="2026-09-01", url="https://d.com/1")]
    wk2 = [dict(wk1[0]), sig("Epsilon Woodcraft", date="2026-09-20", url="https://e.com/1")]
    run(wk1, "2026-09-14", led)
    results = []
    for _ in range(3):
        f, o = run([dict(x) for x in wk2], "2026-09-23", led)
        results.append((sorted((l["company"], l["novelty"]) for l in f),
                        sorted(l["company"] for l in o)))
    check("three passes agree", results[0] == results[1] == results[2], True)
    check("Epsilon still NEW on pass 3", dict(results[2][0]).get("Epsilon Woodcraft"), "NEW")
    check("Delta held back on pass 3", results[2][1], ["Delta Cabinets"])
    rec = load(led)["markets"]["CA"]["companies"][_norm("Delta Cabinets")]
    check("appearances not inflated", rec["appearances"], ["2026-09-14", "2026-09-23"])

    # -------------------------------------------------- 7. name normalisation
    print("\n7. The same company written two ways is one ledger entry")
    check("legal suffix + location stripped",
          _norm("Northfield Cabinets / Northfield Millwork Ltd. (Rivertown, SK)"),
          _norm("Northfield Cabinets (Rivertown)"))
    check("Inc. ignored", _norm("Northfield Panel Inc."), _norm("Northfield Panel (Rivertown, ON)"))
    check("distinct firms stay distinct",
          _norm("Hollowbrook Cabinets") == _norm("Northfield Cabinets"), False)

    # ------------------------------------------- 8. drift only when comparable
    print("\n8. A tier change is only reported when the two scores are comparable")
    # Canadian files before 2026-09-23 carry no company_type, so they scored with
    # the 0.70 "unknown" multiplier. Comparing those tiers against fit-aware ones
    # invents movements - All Wood appeared to rise MONITOR -> WATCH on nothing.
    check("suppressed when incomparable",
          tier_drift({"prev_tier": "MONITOR", "tier": "WATCH", "tier_comparable": False}), "")
    check("reported when comparable",
          tier_drift({"prev_tier": "WATCH", "tier": "MONITOR", "tier_comparable": True}),
          "WATCH -> MONITOR (decayed)")
    check("direction named correctly",
          tier_drift({"prev_tier": "MONITOR", "tier": "HOT", "tier_comparable": True}),
          "MONITOR -> HOT (rose)")

    # -------------------------------------------------------- 9. open_line text
    print("\n9. The bottom-section line reads correctly")
    line = open_line({"times_seen": 1, "tier": "WATCH", "first_seen": "2026-09-14",
                      "signal_age_days": 1, "no_outreach": True})
    check("singulars", "reported 1 time" in line and "signal 1 day old" in line, True)

    # --------------------------------------- 10. A NON-COMPANY IS NEVER A LEAD
    print("\n10. A non-company can never enter the ranking")
    # The 2026-10-02 failure: the ranked list contained one row - "Canadian
    # furniture manufacturing sales - July data", company_type association,
    # score 0.6. A Statistics Canada figure under the heading "Ranked leads".
    # The config already said association and government are never leads; the
    # scorer honoured it, the renderer did not. Penalising is not excluding.
    from radar.report import split_context, split_levers

    stat = {"company": "Canadian furniture manufacturing sales - July data",
            "company_type": "association", "tier": "MONITOR", "score": 0.6,
            "signals": [{"signal_type": "other", "date": "2026-09-30",
                         "summary": "x", "region": "CA", "points": 0.6}]}
    shop = {"company": "Verdun Woodcraft (Montreal, QC)", "company_type": "manufacturer",
            "tier": "HOT", "score": 30.0,
            "signals": [{"signal_type": "expansion", "date": "2026-09-23",
                         "summary": "y", "region": "QC", "points": 30.0}]}
    fund = {"company": "BC Manufacturing Jobs Fund", "company_type": "government",
            "tier": "MONITOR", "score": 1.1,
            "signals": [{"signal_type": "funding_program", "date": "2026-09-18",
                         "summary": "z", "region": "BC", "points": 1.1}]}

    ctx, real = split_context([stat, shop], CFG)
    check("the statistic leaves the ranking", [l["company"] for l in ctx],
          [stat["company"]])
    check("the manufacturer stays", [l["company"] for l in real], [shop["company"]])

    print("\n11. Levers are split BEFORE context, or the funding dies with it")
    # Getting this order wrong demoted all eight market levers to "sector
    # context" - including the $30M BC fund, the most useful item in that report.
    levers, rest = split_levers([fund, stat, shop], CFG_LEVERS)
    ctx2, real2 = split_context(rest, CFG_LEVERS)
    check("the fund is a lever, not context", [l["company"] for l in levers],
          [fund["company"]])
    check("the statistic is still context", [l["company"] for l in ctx2],
          [stat["company"]])
    check("the manufacturer is still a lead", [l["company"] for l in real2],
          [shop["company"]])

    print("\n12. Collection refuses a non-company before it reaches a report")
    from radar.sources import looks_like_a_company as lac
    for name in ("Canadian furniture manufacturing sales - July data",
                 "CNC programmer roles, various (ON)",
                 "US OEM reshoring cohort (2026 Reshoring Survey)"):
        check(f"blocked: {name[:34]}", lac(name)[0], False)
    for name in ("Northfield Cabinets / Northfield Millwork Ltd. (Rivertown, SK)",
                 "Verdun Woodcraft (Montreal, QC)", "Clearspan Doors LLC (Fairfield, NC)",
                 "Larkmoor & Sons (Rivertown, BC)"):
        check(f"allowed: {name[:34]}", lac(name)[0], True)

    # ------------------------------------------- 13. THE FETCH STAGE (listings)
    print("\n13. Source listings are parsed, and stale items rejected")
    # The registry declared 18 of 22 Canadian sources as `access: fetch`, but
    # nothing fetched anything - every source went through the model's search
    # tool. A live run returned four companies, all already reported, none newer
    # than six weeks, on a day the listings carried five new ones.
    import datetime as _dt
    from radar.fetcher import extract_items, _parse_date

    for raw, want in (("On Oct 7, 2026", "2026-10-07"),
                      ("September 30, 2026", "2026-09-30"),
                      ("2026-10-14", "2026-10-14"),
                      ("15 October 2026", "2026-10-15"),
                      ("no date at all", None)):
        check(f"date: {raw[:22]}", _parse_date(raw), want)

    page = """
    <a href="/new-award/">Manufacturer lands federal support for automation</a>
      <span>Oct 7, 2026</span>
    <a href="https://elsewhere.example.com/x/">A second manufacturer expands its plant</a>
      <span>Oct 14, 2026</span>
    <a href="/ancient/">An expansion announced three years ago</a>
      <span>November 16, 2023</span>
    <a href="/lastyear/">An award from last October</a><span>Oct 29, 2025</span>
    <a href="#top">Top</a><a href="/subscribe">Subscribe</a>
    """
    got = extract_items(page, "https://source.example.ca", within_days=45,
                        today=_dt.date(2026, 10, 22))
    titles = " ".join(i["title"] for i in got)
    check("recent items kept", len(got), 2)
    check("three-year-old item rejected", "three years ago" in titles, False)
    check("last-October item rejected", "last October" in titles, False)
    check("navigation links ignored", "Subscribe" in titles, False)
    check("relative URL made absolute",
          all(i["url"].startswith("http") for i in got), True)
    check("newest first", [i["date"] for i in got],
          sorted((i["date"] for i in got), reverse=True))

    test_trading_names_in_either_order_are_one_company()
    test_a_bracketed_town_never_becomes_an_alias()

    print(f"\n{'-'*60}\n{len(PASS)} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
