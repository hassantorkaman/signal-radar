#!/usr/bin/env python3
"""
Process fit (M22) and citation verification (M23).

Both bugs came out of one report row. A collected signal named a mass-timber
company, carried a transformer-insulation plant's URL and date, and ranked
WATCH near the top of a Canadian report. Two independent failures:

  M22  Nothing asked what the company MAKES. `company_fit` scores what a
       business IS, and a pulp mill, a pressboard plant and a cabinet shop are
       all `manufacturer` at 1.0.

  M23  Nothing checked that the cited page mentions the company at all.

Every case below is drawn from real rows. The out-of-scope cases are things the
model actually ranked; the in-scope cases are things that must never be demoted
by a fix aimed at the first group.

Run:  python3 tests/test_fit_and_citations.py
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from radar.citations import check as cite_check
from radar.citations import distinctive_tokens, page_mentions
from radar.process_fit import CORE, OUT_OF_SCOPE, _hit, classify

PASS, FAIL = [], []


def chk(label, got, want):
    ok = got == want
    (PASS if ok else FAIL).append(label)
    print(f"  {'ok  ' if ok else 'FAIL'} {label}"
          + ("" if ok else f"   got {got!r}, want {want!r}"))


def fit(company, summary):
    return classify({"company": company, "summary": summary})[0]


# ------------------------------------------------------------------ M22
def test_out_of_scope_is_demoted():
    print("\nM22 - wood companies whose factories contain none of our machines\n")
    cases = [
        ("a transformer-insulation plant (London, ON)",
         "A $478.8 million pressboard plant turning wood fibre into "
         "electrical-grade insulation and laminated board for high-voltage "
         "transformers."),
        ("a wood-preserving plant (Scotland County, NC)",
         "Lumber treatment manufacturing facility, $40 million investment, "
         "pressure treating."),
        ("a dissolving-pulp mill",
         "a specialty-cellulose company pulp mill producing dissolving pulp and "
         "cellulose specialities."),
        ("Northern Pellet Co",
         "New wood pellet line for the biomass export market."),
        ("Riverside Tissue Mill",
         "Paper mill expansion adding a tissue machine."),
    ]
    for co, summ in cases:
        chk(f"demoted: {co[:40]}", fit(co, summ), 0.2)


def test_in_scope_is_untouched():
    print("\nM22 - everything we actually sell to must be unaffected\n")
    cases = [
        ("Harborview Furniture (Greenville, NC)",
         "Family-owned manufacturer of hospitality furniture expanding by "
         "56,260 sq ft."),
        ("a mass-timber manufacturer (Northgate, ON)",
         "Mass timber manufacturer adding a glulam line alongside its CLT line."),
        ("Hollowbrook Cabinets",
         "Will modernize its operations with new equipment and adopt new "
         "technology."),
        ("Rockshield Engineered Wood Products ULC",
         "Liquidating an LVL and veneer plant including a 96-inch veneer line."),
        ("a modular builder (Fairfield, CA)",
         "Auctioning 700 lots of cabinet manufacturing equipment including "
         "CNC machining centres and edgebanders."),
        ("a component producer",
         "Completed a robotic roof truss manufacturing line."),
        ("an upholstery maker",
         "Acquiring and integrating an automated cutting system for "
         "made-to-order upholstered furniture."),
    ]
    for co, summ in cases:
        chk(f"kept: {co[:40]}", fit(co, summ), 1.0)


def test_core_beats_out_of_scope():
    print("\nM22 - what a company SELLS decides the fit, not what it installs\n")
    chk("cabinet maker installing a biomass boiler is still a cabinet maker",
        fit("Acme Cabinets (Barrie, ON)",
            "Installing a biomass boiler to heat its cabinet plant."), 1.0)
    chk("furniture maker switching to pellet heating is unaffected",
        fit("Lakeview Furniture",
            "Converting to wood pellet heating at its furniture factory."), 1.0)


def test_commentary_cannot_rescue_an_out_of_scope_row():
    print("\nM22 - the bug that got through the first version of this fix\n")
    # The first implementation scanned the WHOLE summary for core terms. An
    # analyst note reading "closer to paper and board manufacturing than to
    # panel processing" contains "panel", so the transformer plant was rescued
    # by a sentence explaining why it was NOT a panel shop.
    chk("a later sentence saying it is NOT panel work does not rescue it",
        fit("a transformer-insulation plant",
            "A pressboard plant for transformer insulation. Narrow fit: the "
            "process is closer to paper and board manufacturing than to panel "
            "processing or machining."), 0.2)
    chk("a competitor comparison in the summary does not rescue it",
        fit("Northwoods Pulp",
            "Pulp mill expansion. Unlike a cabinet or millwork shop, nothing "
            "here is machined."), 0.2)


def test_word_boundaries():
    print("\nM22 - term matching must not collide with ordinary English\n")
    chk("'door' does not match 'outdoor'", _hit("door", "an outdoor shelter"), False)
    chk("'door' matches 'doors'", _hit("door", "makes doors"), True)
    chk("'cabinet' matches 'cabinetry'", _hit("cabinet", "custom cabinetry"), True)
    chk("'panel' matches 'panels'", _hit("panel", "cuts panels"), True)
    chk("term lists are non-empty", bool(CORE) and bool(OUT_OF_SCOPE), True)


def test_fit_is_disableable_and_explains_itself():
    print("\nM22 - a keyword model is sometimes wrong, so it shows its working\n")
    m, why = classify({"company": "Northwoods Pulp", "summary": "pulp mill"})
    chk("a demotion carries a reason", bool(why), True)
    chk("the reason names the matched term", "pulp" in why, True)
    m2, why2 = classify({"company": "Northwoods Pulp", "summary": "pulp mill"},
                        {"process_fit": {"enabled": False}})
    chk("can be switched off in config", m2, 1.0)
    m3, _ = classify({"company": "Northwoods Pulp", "summary": "pulp mill"},
                     {"process_fit": {"multiplier": 0.5}})
    chk("multiplier is configurable", m3, 0.5)
    chk("an empty signal does not crash", classify({})[0], 1.0)


# ------------------------------------------------------------------ M23
HITACHI_PAGE = (
    "a transformer-insulation plant to build Canada's first transformer insulation factory in "
    "London, Ontario. a transformer-insulation plant is investing $478.8 million in a "
    "pressboard plant producing electrical-grade insulation.")


def test_distinctive_tokens():
    print("\nM23 - which words in a name are worth searching a page for\n")
    chk("legal suffixes and generic words dropped",
        distinctive_tokens("Larkmoor & Sons Ltd. (Rivertown, BC)"),
        ["larkmoor", "rivertown"])
    chk("location in brackets is kept - a town name is distinctive",
        "fairfield" in distinctive_tokens("Modular Build Co (Fairfield, CA)"),
        True)
    chk("a name made only of generic words yields nothing",
        distinctive_tokens("Wood Products Manufacturing Inc."), [])
    chk("empty name does not crash", distinctive_tokens(""), [])
    chk("None does not crash", distinctive_tokens(None), [])


def test_the_real_mismatch_is_caught():
    print("\nM23 - the row that started this: right page, wrong company\n")
    sigs = [
        {"company": "a mass-timber manufacturer (Northgate, ON)", "url": "https://x.test/transformer-plant",
         "summary": "mass timber expansion"},
        {"company": "a transformer-insulation plant (London, ON)",
         "url": "https://x.test/transformer-plant", "summary": "pressboard plant"},
    ]
    kept, rejected = cite_check(sigs, fetch=lambda u, **k: (HITACHI_PAGE, None),
                           verbose=False)
    chk("the mismatched row is rejected", len(rejected), 1)
    chk("it is the right one", rejected[0]["company"].startswith("a mass-timber manufacturer"), True)
    chk("the correctly cited row survives", len(kept), 1)
    chk("and is marked verified", kept[0]["citation"], "verified")
    chk("the rejection explains itself",
        "does not mention" in rejected[0]["citation_note"], True)


def test_unreadable_page_is_never_rejected():
    print("\nM23 - a 403 is our problem, not the signal's\n")
    for err in ("HTTP 403", "HTTP 503", "TimeoutError: read timed out"):
        kept, rejected = cite_check(
            [{"company": "Hollowbrook Cabinets", "url": "https://y.test/a"}],
            fetch=lambda u, **k: (None, err), verbose=False)
        chk(f"{err:<32} keeps the signal", (len(kept), len(rejected)), (1, 0))
        chk(f"{err:<32} marks it unverified", kept[0]["citation"], "unverified")


def test_unnamed_company_passes_through():
    print("\nM23 - a name with nothing distinctive cannot be checked either way\n")
    kept, rejected = cite_check(
        [{"company": "Wood Products Manufacturing Inc.", "url": "https://z.test/a"}],
        fetch=lambda u, **k: ("some unrelated page text", None), verbose=False)
    chk("kept rather than rejected", (len(kept), len(rejected)), (1, 0))
    chk("marked unnamed", kept[0]["citation"], "unnamed")


def test_each_url_is_fetched_once():
    print("\nM23 - two signals from one article must not cost two requests\n")
    calls = []

    def counting_fetch(url, **kw):
        calls.append(url)
        return ("an upholstery maker and a contract furniture maker land federal support", None)

    sigs = [{"company": "an upholstery maker", "url": "https://a.test/award"},
            {"company": "a contract furniture maker", "url": "https://a.test/award"}]
    kept, rejected = cite_check(sigs, fetch=counting_fetch, verbose=False)
    chk("one request for two signals", len(calls), 1)
    chk("both verified", [s["citation"] for s in kept], ["verified", "verified"])


def test_limit_does_not_silently_drop():
    print("\nM23 - the request cap must not lose findings\n")
    sigs = [{"company": f"Company {i} Distinctive{i}", "url": f"https://q.test/{i}"}
            for i in range(6)]
    kept, rejected = cite_check(sigs, fetch=lambda u, **k: ("nothing here", None),
                           verbose=False, limit=2)
    chk("every signal is still accounted for", len(kept) + len(rejected), 6)
    chk("the ones past the cap are kept, not dropped",
        sum(1 for s in kept if s["citation"] == "unverified"), 4)


# --------------------------------------------- screened out of the ranking
def test_split_screened_removes_demoted_leads():
    print("\nScreening - a demoted row must leave the ranking, not just score low\n")
    from radar.report import split_screened

    def lead(co, fits, ctype="manufacturer"):
        return {"company": co, "company_type": ctype, "score": 1.0,
                "signals": [{"process_fit": f, "process_fit_why":
                             "process fit: nothing we machine" if f < 1 else "",
                             "summary": "x", "date": "2026-11-05"} for f in fits]}

    leads = [lead("Baywood Kitchens", [1.0], "cabinet_maker"),
             lead("a sawmill operator", [0.2]),
             lead("a pulp mill", [0.2]),
             lead("a finger-joint plant", [0.2], "component_producer")]
    screened, companies = split_screened(leads, {})
    chk("three screened out", len(screened), 3)
    chk("one real lead left", [l["company"] for l in companies], ["Baywood Kitchens"])
    chk("the reason travels with the row",
          bool(screened[0].get("screened_why")), True)


def test_one_good_signal_keeps_a_company_in():
    print("\nA cabinet shop that also runs a chipper is still a cabinet shop\n")
    from radar.report import split_screened
    mixed = [{"company": "Hybrid Co", "company_type": "cabinet_maker", "score": 1.0,
              "signals": [{"process_fit": 0.2, "process_fit_why": "chipper",
                           "summary": "x", "date": "2026-11-05"},
                          {"process_fit": 1.0, "process_fit_why": "",
                           "summary": "new edgebander", "date": "2026-11-05"}]}]
    screened, companies = split_screened(mixed, {})
    chk("not screened - one signal survived", len(screened), 0)
    chk("stays in the ranking", len(companies), 1)


def test_screening_can_be_switched_off():
    print("\nThe screen is a judgement call, so it has an off switch\n")
    from radar.report import split_screened
    leads = [{"company": "a sawmill operator", "company_type": "manufacturer", "score": 1.0,
              "signals": [{"process_fit": 0.2, "summary": "x", "date": "2026-11-05"}]}]
    s, c = split_screened(leads, {"screen_out_poor_fit": False})
    chk("off: nothing screened", (len(s), len(c)), (0, 1))
    s, c = split_screened(leads, {"screened_below": 0.1})
    chk("floor lowered below the score: nothing screened", (len(s), len(c)), (0, 1))
    s, c = split_screened([{"company": "No signals", "signals": []}], {})
    chk("a lead with no signals is never screened", (len(s), len(c)), (0, 1))


def test_split_order_is_levers_then_context_then_screened():
    print("\nSplit ORDER - this exact ordering has been got wrong before\n")
    from radar.report import split_levers, split_context, split_screened
    cfg = {"market_levers": {"enabled": True, "signal_types": ["funding_program"]},
           "context_company_types": ["government", "association"]}

    # A tax measure is company_type: government AND carries no process_fit.
    # Split it as context first and the best item in the report becomes
    # background reading; screen it first and it is judged on a machine
    # family it does not have.
    lever = {"company": "Ontario Competitiveness Tax Cut", "company_type": "government",
             "score": 0.6, "signals": [{"signal_type": "funding_program",
                                        "summary": "100% write-off", "date": "2026-10-28"}]}
    stats = {"company": "Furniture sales - July data", "company_type": "association",
             "score": 0.5, "signals": [{"signal_type": "other", "summary": "s",
                                        "date": "2026-10-01"}]}
    mill = {"company": "a sawmill operator", "company_type": "manufacturer", "score": 3.7,
            "signals": [{"signal_type": "grant_award", "process_fit": 0.2,
                         "process_fit_why": "sawmill", "summary": "s",
                         "date": "2026-10-28"}]}
    shop = {"company": "Baywood Kitchens", "company_type": "cabinet_maker", "score": 17.7,
            "signals": [{"signal_type": "grant_award", "process_fit": 1.0,
                         "summary": "s", "date": "2026-10-23"}]}

    levers, rest = split_levers([lever, stats, mill, shop], cfg)
    context, rest = split_context(rest, cfg)
    screened, companies = split_screened(rest, cfg)

    chk("the lever survives as a lever",
          [l["company"] for l in levers], ["Ontario Competitiveness Tax Cut"])
    chk("the statistic is context",
          [l["company"] for l in context], ["Furniture sales - July data"])
    chk("the sawmill is screened",
          [l["company"] for l in screened], ["a sawmill operator"])
    chk("only the cabinet shop is ranked",
          [l["company"] for l in companies], ["Baywood Kitchens"])


def main():
    test_out_of_scope_is_demoted()
    test_in_scope_is_untouched()
    test_core_beats_out_of_scope()
    test_commentary_cannot_rescue_an_out_of_scope_row()
    test_word_boundaries()
    test_fit_is_disableable_and_explains_itself()
    test_distinctive_tokens()
    test_the_real_mismatch_is_caught()
    test_unreadable_page_is_never_rejected()
    test_unnamed_company_passes_through()
    test_each_url_is_fetched_once()
    test_limit_does_not_silently_drop()
    test_split_screened_removes_demoted_leads()
    test_one_good_signal_keeps_a_company_in()
    test_screening_can_be_switched_off()
    test_split_order_is_levers_then_context_then_screened()
    print(f"\n{'-' * 62}\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("failed: " + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
