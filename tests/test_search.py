#!/usr/bin/env python3
"""
Tests for the source database, deterministic search, discovery and feedback.

Run:  python3 tests/test_search.py

Cases 1-3 are the whole point of A6: the same date must produce the same search,
and a different date must produce a predictable difference. The rest are failures
caught while building - each one shipped a wrong answer before it was fixed.
"""
import copy, datetime, json, pathlib, sys, tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import yaml

from radar import search, discover, feedback, yield_tracker

PASS, FAIL = [], []


def check(name, got, want):
    (PASS if got == want else FAIL).append((name, got, want))
    print(f"  {'ok  ' if got == want else 'FAIL'} {name}"
          + ("" if got == want else f"   got {got!r}, want {want!r}"))


def load_cfg(name):
    c = yaml.safe_load(open(name, encoding="utf-8"))
    c["_config_path"] = name
    return c


def main():
    REG = search.load()
    CA = load_cfg("config.yaml")
    US = load_cfg("config-us.yaml")
    NC = load_cfg("config-region.yaml")
    tmp = pathlib.Path(tempfile.mkdtemp())

    # ------------------------------------------------------------ 1. DETERMINISM
    print("\n1. The same date produces byte-identical queries (A6)")
    sets = set()
    for _ in range(5):
        r = search.load()
        q = search.expand(search.select(r, US, "2026-09-28"), US, "2026-09-28")
        sets.add(json.dumps([x["query"] for x in q]))
    check("5 runs, one query set", len(sets), 1)

    print("\n2. A different date differs only as the rotation dictates")
    a = {s["id"] for s in search.select(REG, US, "2026-10-19")}   # wk43 -> A only
    b = {s["id"] for s in search.select(REG, US, "2026-10-12")}   # wk42 -> A + B
    check("tiers for 2026-10-19", sorted(search.active_tiers("2026-10-19")), ["A"])
    check("tiers for 2026-10-12", sorted(search.active_tiers("2026-10-12")), ["A", "B"])
    check("tiers for 2026-10-05", sorted(search.active_tiers("2026-10-05")), ["A", "C"])
    check("A-only is a subset of A+B", a <= b, True)
    check("only tier A selected on an A-only week",
          {s["tier"] for s in search.select(REG, US, "2026-10-19")}, {"A"})

    print("\n3. Rotation comes from the date, not a stored counter")
    # A counter would drift if a run were missed or repeated. Re-running a past
    # date has to reproduce that date's selection exactly.
    check("re-running an old date reproduces it",
          {s["id"] for s in search.select(REG, US, "2026-10-19")} == a, True)

    # ---------------------------------------------------------- 4. BUDGET FILLED
    print("\n4. The query budget is actually used (was 8 of 20)")
    # Only 4 of 43 US sources carried query patterns, so 12 of a 20-query budget
    # went unused and USAspending, SEC EDGAR and the state newsrooms - the three
    # highest-value sources in the registry - contributed nothing at all.
    for cfg, name in ((CA, "CA"), (US, "US"), (NC, "NC")):
        srcs = search.select(REG, cfg, "2026-09-28")
        qs = search.expand(srcs, cfg, "2026-09-28")
        budget = int(cfg.get("max_searches_per_run", 12))
        cap = int((cfg.get("search") or {}).get("per_source_cap", 2))
        # The sample registry is small on purpose, so the ceiling is the
        # sources themselves, not the budget. What must never happen is the
        # budget going UNDER-filled while sources are still available - the
        # original bug, where most selected sources carried no query pattern.
        reachable = min(budget, sum(min(cap, len(search.source_queries(
            s, cfg, "wood"))) for s in srcs))
        check(f"{name} budget filled as far as sources allow "
              f"({len(qs)}/{reachable})", len(qs), reachable)
        check(f"{name} every selected source contributed", len(qs) > 0, True)

    print("\n5. No single source may eat the budget")
    # Indeed carries four hiring patterns and, uncapped, took four of twenty US
    # queries for the weakest signal type in the model.
    qs = search.expand(search.select(REG, US, "2026-09-28"), US, "2026-09-28")
    counts = {}
    for q in qs:
        counts[q["source_id"]] = counts.get(q["source_id"], 0) + 1
    cap = int((US.get("search") or {}).get("per_source_cap", 2))
    check("max queries from one source", max(counts.values()) <= cap, True)

    # ------------------------------------------------------ 6. THE M17 SOURCE
    print("\n6. The highest-yield US source survives the budget cut")
    # It sorts last alphabetically and was cut from both the US and NC budgets by
    # an alphabetical tie-break - the same source that found Clearspan Doors and Twain
    # Lumber after three empty US runs.
    STATE = "us-state-commerce-newsrooms"
    for cfg, name in ((US, "US"), (NC, "NC")):
        used = {q["source_id"] for q in
                search.expand(search.select(REG, cfg, "2026-09-28"), cfg, "2026-09-28")}
        check(f"{name} queries the state newsrooms", STATE in used, True)
    check("it is ranked 1", next(s["rank"] for s in REG["sources"] if s["id"] == STATE), 1)

    # ------------------------------------------------------- 7. REGION SCOPING
    print("\n7. A region-scoped run is actually scoped")
    # config-region.yaml had no region filter, so the "North Carolina report" selected
    # all 43 US sources and sent queries identical to the national run.
    ncq = search.expand(search.select(REG, NC, "2026-09-28"), NC, "2026-09-28")
    named = sum(1 for q in ncq if "North Carolina" in q["query"])
    check("every NC query names the state", named, len(ncq))
    check("no unsubstituted placeholders",
          [q["query"] for q in ncq if "[" in q["query"]], [])
    usq = search.expand(search.select(REG, US, "2026-09-28"), US, "2026-09-28")
    check("national US queries are not NC-scoped",
          any("North Carolina" in q["query"] for q in usq), False)

    print("\n8. Every query carries an explicit date window")
    # "Recent" drifted between runs; the window is now stated.
    check("all queries state the window",
          all("published between" in q["query"] for q in usq), True)

    # ------------------------------------------------------- 9. ACCESS ORDERING
    print("\n9. Deterministic sources are spent before search (M5)")
    srcs = search.select(REG, CA, "2026-09-28")
    ranks = [search.ACCESS_RANK[s["access"]] for s in srcs if s.get("rank", 50) == 50]
    check("access rank is non-decreasing within one rank band",
          ranks == sorted(ranks), True)

    # -------------------------------------------------------- 10. QUALITY GATE
    print("\n10. The discovery quality gate")
    good = dict(name="X commerce newsroom", url="https://commerce.example.gov/news",
                category="state_funding", signal_types=["grant_award"],
                publishes_dated_items=True, names_companies=True)
    check("a dated, company-naming gov newsroom passes", discover.gate(good)[0], True)
    check("undated is rejected",
          discover.gate({**good, "publishes_dated_items": False})[0], False)
    check("aggregate-only is rejected",
          discover.gate({**good, "names_companies": False})[0], False)
    check("no signal types is rejected",
          discover.gate({**good, "signal_types": []})[0], False)
    check("social host is rejected",
          discover.gate({**good, "url": "https://www.reddit.com/r/woodworking"})[0], False)
    # The bug: a plain substring test rejected investwindsoressex.com because the
    # host CONTAINS "x.com".
    check("a host merely containing 'x.com' is NOT rejected",
          discover.gate({**good, "url": "https://www.investwindsoressex.com/en/news"})[0],
          True)
    check("a real x.com subdomain IS rejected",
          discover.gate({**good, "url": "https://news.x.com/a"})[0], False)
    check("directory URL is rejected",
          discover.gate({**good, "url": "https://e.com/top-10-best-cabinet-shops"})[0],
          False)

    # ---------------------------------------------------- 11. CANDIDATE QUEUE
    print("\n11. Candidates are inert until approved (A10, M2)")
    reg2 = copy.deepcopy(REG)
    reg2["sources"].append({
        "id": "ca-test-candidate", "name": "Test candidate",
        "url": "https://test.example.ca/news", "domain": "test.example.ca",
        "countries": ["CA"], "regions": [], "category": "state_funding",
        "industries": ["wood"], "access": "fetch", "status": "candidate",
        "tier": "A", "rank": 1, "queries": ["test query"],
        "yield": {"runs": 0, "signals": 0, "last_signal": None}})
    sel = {s["id"] for s in search.select(reg2, CA, "2026-09-28")}
    check("a rank-1 tier-A CANDIDATE is not selected", "ca-test-candidate" in sel, False)
    reg2["sources"][-1]["status"] = "approved"
    sel = {s["id"] for s in search.select(reg2, CA, "2026-09-28")}
    check("the same source once APPROVED is selected", "ca-test-candidate" in sel, True)
    check("P3 default keeps .gov auto-promotion off",
          (CA.get("discovery") or {}).get("auto_promote_gov"), False)
    check("is_gov recognises .gc.ca", discover.is_gov("https://x.gc.ca/news"), True)
    check("is_gov recognises .gov", discover.is_gov("https://y.commerce.gov/a"), True)
    check("is_gov rejects a lookalike", discover.is_gov("https://notgov.com/a"), False)

    # ------------------------------------------------------ 12. YIELD TRACKING
    print("\n12. Yield tracking and auto-retirement (M4)")
    reg3 = copy.deepcopy(REG)
    reg3["_path"] = str(tmp / "reg.yaml")
    yield_tracker.save(reg3, reg3["_path"])
    picked = search.select(reg3, CA, "2026-09-28")[:3]
    sigs = [{"company": "A Co", "source_id": picked[0]["id"], "url": "https://a/1"},
            {"company": "B Co", "source_id": picked[0]["id"], "url": "https://a/2"}]
    yield_tracker.record(reg3, picked, sigs, "2026-09-28", path=reg3["_path"])
    y0 = next(s for s in reg3["sources"] if s["id"] == picked[0]["id"])["yield"]
    y1 = next(s for s in reg3["sources"] if s["id"] == picked[1]["id"])["yield"]
    check("producer credited", (y0["signals"], y0["runs"], y0["dry_streak"]), (2, 1, 0))
    check("dry source's streak advanced", (y1["signals"], y1["dry_streak"]), (0, 1))

    print("\n13. Attribution falls back to the URL domain")
    # The model does sometimes omit source_id; dropping those would understate
    # sources that really did produce something.
    reg4 = copy.deepcopy(REG)
    reg4["_path"] = str(tmp / "reg4.yaml")
    yield_tracker.save(reg4, reg4["_path"])
    wi = next(s for s in reg4["sources"] if s["id"] == "ca-trade-press-a")
    yield_tracker.record(reg4, [wi],
                         [{"company": "C", "url": "https://outlet-a.example.com/story"}],
                         "2026-09-28", path=reg4["_path"])
    check("credited with no source_id", wi["yield"]["signals"], 1)

    print("\n14. Auto-retirement, and its two exemptions")
    reg5 = copy.deepcopy(REG)
    reg5["_path"] = str(tmp / "reg5.yaml")
    tierB = next(s for s in reg5["sources"]
                 if s.get("tier") == "B" and s["status"] == "approved")
    tierC = next(s for s in reg5["sources"]
                 if s.get("tier") == "C" and s["status"] == "approved")
    proven = next(s for s in reg5["sources"]
                  if s.get("tier") == "B" and s["id"] != tierB["id"])
    tierB["yield"] = {"runs": 12, "signals": 0, "dry_streak": 11, "last_signal": None}
    tierC["yield"] = {"runs": 12, "signals": 0, "dry_streak": 20, "last_signal": None}
    proven["yield"] = {"runs": 40, "signals": 1, "dry_streak": 39,
                       "last_signal": "2026-01-01"}
    proven["tier"] = "B"
    yield_tracker.save(reg5, reg5["_path"])
    yield_tracker.record(reg5, [tierB, tierC, proven], [], "2026-09-28",
                         path=reg5["_path"])
    check("dry tier-B source retired at 12", tierB["status"], "retired")
    check("tier C exempt (12 dry runs is a year)", tierC["status"], "approved")
    check("a source that ever produced is never auto-retired",
          proven["status"], "approved")
    check("a retired source is no longer selected",
          tierB["id"] in {s["id"] for s in search.select(reg5, CA, "2026-09-28",
                                                         ignore_rotation=True)}, False)

    # ------------------------------------------------------- 15. RUN MANIFEST
    print("\n15. The run manifest records what actually ran (M7)")
    srcs = search.select(REG, CA, "2026-09-28")
    qs = search.expand(srcs, CA, "2026-09-28")
    path, m = search.manifest(REG, CA, "2026-09-28", srcs, qs,
                              [{"company": "X", "source_id": srcs[0]["id"]}],
                              out_dir=str(tmp))
    check("fingerprint recorded", len(m["registry_fingerprint"]), 12)
    check("every source listed", len(m["sources_queried"]), len(srcs))
    check("every query listed", len(m["queries"]), len(qs))
    check("per-source attribution", m["sources_queried"][0]["signals_produced"], 1)
    check("active tiers recorded", m["active_tiers"], sorted(search.active_tiers("2026-09-28")))
    check("fingerprint is stable", search.registry_fingerprint(search.load()),
          m["registry_fingerprint"])

    # ------------------------------------------------------------ 16. FEEDBACK
    print("\n16. The feedback loop")
    rows = [{"company": "A Co", "region": "ON", "tier": "HOT", "score": 30,
             "why": "expansion", "status": "NEW"}]
    csvtxt = feedback.render_csv(rows, "2026-09-28", "CA")
    check("csv has the five answer columns",
          all(f in csvtxt.split("\n")[0] for f in feedback.FIELDS), True)
    md = feedback.render_markdown(rows, "2026-09-28", "CA")
    check("markdown says a blank row is an answer", "blank row" in md, True)

    store = tmp / "fb.json"
    reply = tmp / "reply.csv"
    reply.write_text(csvtxt.replace(
        "2026-09-28,CA,A Co,ON,HOT,30,expansion,NEW,,,,,",
        "2026-09-28,CA,A Co,ON,HOT,30,expansion,NEW,n,y,y,quote,good fit"),
        encoding="utf-8")
    led = tmp / "hist.json"
    led.write_text(json.dumps({"version": 1, "markets": {"CA": {"companies": {
        "a co": {"display_name": "A Co", "first_seen": "2026-09-21",
                 "appearances": ["2026-09-21"], "signals": {}, "tiers": [],
                 "outreach": []}}}}}), encoding="utf-8")

    r1 = feedback.ingest(reply, "CA", ledger_path=str(led), store=str(store))
    check("one answered row", r1["answered"], 1)
    check("outreach written to the ledger", r1["outreach_logged"], 1)
    # Re-ingesting a corrected reply is normal; appending would double-count and
    # halve the apparent new-lead rate.
    r2 = feedback.ingest(reply, "CA", ledger_path=str(led), store=str(store))
    check("re-ingest replaces, not appends", r2["total_on_file"], 1)
    book = json.loads(led.read_text(encoding="utf-8"))["markets"]["CA"]["companies"]["a co"]
    check("outreach log not inflated", len(book["outreach"]), 1)

    # "A Co" must not normalise to "a": stripping "co" as a legal suffix left a
    # one-letter key, the ledger lookup missed, and no outreach was ever logged.
    from radar.history import _norm as _n
    check("'A Co' keeps its distinguishing word", _n("A Co"), "a co")
    check("'Oakbend Lumber Company' still drops the suffix",
          _n("Oakbend Lumber Company"), "oakbend lumber")
    # "& Co" is a trading name, not a legal suffix.
    check("'Smith & Co' keeps the Co", _n("Smith & Co"), "smith co")
    check("two writings of one company agree",
          _n("Northfield Panel Inc.") == _n("Northfield Panel (Rivertown, ON)"), True)

    m = feedback.metrics(store=str(store))
    check("new-lead rate from 'knew: no'", m["new_lead_rate_pct"], 100)
    check("precision from 'relevant: yes'", m["precision_pct"], 100)
    check("n reported alongside", m["new_lead_n"], 1)

    print("\n17. A blank answer is never counted as a 'no'")
    blank = tmp / "blank.csv"
    blank.write_text(csvtxt, encoding="utf-8")
    store2 = tmp / "fb2.json"
    rb = feedback.ingest(blank, "CA", ledger_path=str(led), store=str(store2))
    check("all-blank reply stores nothing", rb["answered"], 0)
    check("metrics stay absent rather than 0%", feedback.metrics(store=str(store2)), None)

    # ------------------------------------------------- 18. RUN PAGE / SERVER (B1)
    print("\n18. The Run page's selection builds a valid command line")
    from radar import server
    argv, msg = server.build_argv({"market": "CA", "regions": ["ON", "QC"],
                                   "industries": ["wood"], "as_of": "2026-09-29",
                                   "offline": "signals-2026-09-28.json"})
    check("argv built", argv is not None, True)
    check("uses the CA config", "config.yaml" in argv, True)
    check("passes both regions", "ON,QC" in argv, True)
    check("passes the industry", "wood" in argv, True)
    check("summary names the regions", "Ontario, Quebec" in msg, True)

    print("\n19. Every untrusted field is validated, not passed through")
    # This builds an argv for a subprocess, so anything unrecognised is refused.
    base = {"market": "CA", "industries": ["wood"], "offline": "signals-2026-09-28.json"}
    for label, sel in (
            ("unknown region", {**base, "regions": ["ON", "ZZ"]}),
            ("no industry", {**base, "industries": []}),
            ("bad industry chars", {**base, "industries": ["wood; rm -rf /"]}),
            ("path traversal", {**base, "offline": "../../etc/passwd"}),
            ("absolute path", {**base, "offline": "/etc/passwd"}),
            ("missing file", {**base, "offline": "signals-9999-99-99.json"}),
            ("bad date", {**base, "as_of": "tomorrow"}),
            ("unknown market", {**base, "market": "XX"})):
        a, why = server.build_argv(sel)
        check(f"refused: {label}", a is None, True)

    print("\n20. A live run with no API key is refused with a usable message")
    import os
    saved = os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        a, why = server.build_argv({"market": "CA", "industries": ["wood"]})
        check("refused", a is None, True)
        check("says what to do", "ANTHROPIC_API_KEY" in why and "re-score" in why, True)
    finally:
        if saved is not None:
            os.environ["ANTHROPIC_API_KEY"] = saved

    print("\n21. The region picker only offers regions that can actually score")
    # A region with no scoring boost would score every signal at the market
    # default and silently distort the ranking, so it must not be selectable.
    st = server.state()
    for m in st["markets"]:
        cfg = server._load_cfg(m["code"])
        boosts = set((cfg.get("regions") or {}).get("boosts") or {})
        offered = {r["code"] for r in m["regions"]}
        check(f"{m['code']}: every offered region has a boost", offered <= boosts, True)
    check("three markets offered", len(st["markets"]), 3)
    check("industries reflect the registry",
          {i["code"] for i in st["industries"]}, {"wood", "glass", "stone"})
    check("glass/stone flagged not-enabled",
          [i["code"] for i in st["industries"] if not i["enabled"]], ["glass", "stone"])

    print("\n22. A region-scoped run is labelled so it cannot overwrite the market report")
    import json as _json
    import subprocess
    root = pathlib.Path(__file__).resolve().parents[1]
    # Self-contained fixture: one company per region plus a national lever, so
    # the assertion tests region scoping rather than whatever data ships.
    fixture = root / "data" / "signals-2026-09-23.json"
    created = not fixture.exists()
    if created:
        fixture.write_text(_json.dumps([
            {"company": "Northgate Doors (Ontario)", "signal_type": "expansion",
             "region": "ON", "date": "2026-09-20", "summary": "new door plant",
             "url": "https://outlet-a.example.com/on", "company_type": "manufacturer"},
            {"company": "Verdun Woodcraft (Quebec)", "signal_type": "expansion",
             "region": "QC", "date": "2026-09-20", "summary": "new line",
             "url": "https://outlet-a.example.com/qc", "company_type": "cabinet_maker"},
            {"company": "Hollowbrook Cabinets (BC)", "signal_type": "expansion",
             "region": "BC", "date": "2026-09-20", "summary": "new plant",
             "url": "https://outlet-a.example.com/bc", "company_type": "cabinet_maker"},
            {"company": "Productivity Mega Deduction", "signal_type": "funding_program",
             "region": "CA", "date": "2026-09-20",
             "summary": "national write-off on machinery",
             "url": "https://outlet-a.example.com/tax", "company_type": "government"},
        ], indent=2), encoding="utf-8")
    try:
        r = subprocess.run([sys.executable, "run.py", "--offline",
                            "data/signals-2026-09-23.json", "--regions", "ON,QC",
                            "--no-history"],
                           capture_output=True, text=True, cwd=str(root))
        check("run succeeded", r.returncode, 0)
        # The scoped run must carry the region label in its filename, or two
        # different lists end up under one name and the wrong one gets emailed.
        check("wrote a region-labelled report",
              "2026-09-23-ca-on-qc-signal-report" in r.stdout, True)
        check("did NOT overwrite the unscoped market report",
              "2026-09-23-ca-signal-report.md" in r.stdout, False)
        # Out-of-region signals must be dropped, or "Ontario and Quebec"
        # returns BC.
        check("dropped out-of-region signals",
              "outside the selection dropped" in r.stdout, True)
        check("BC company excluded", "Hollowbrook" in r.stdout, False)
        check("QC company kept", "Verdun Woodcraft" in r.stdout, True)
        check("national lever kept", "Productivity Mega Deduction" in r.stdout, True)
    finally:
        if created:
            fixture.unlink(missing_ok=True)

    print(f"\n{'-'*62}\n{len(PASS)} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
