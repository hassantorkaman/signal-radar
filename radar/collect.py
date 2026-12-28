"""
Collect buying signals via Claude API + web search -> data/signals-YYYY-MM-DD.json

Two prompt paths:

  1. Registry-driven (preferred). If the config names a `source_registry`, the
     prompt is built by radar/sources.py from that registry, so every run uses
     the same approved source list and the same extraction rules. Collected
     signals are then validated against the registry and anything that fails is
     written to a companion -rejected.json file rather than silently dropped.

  2. Legacy. If no registry is configured (the original Canada setup), the
     inline prompt below is used, unchanged.
"""
import json, re, datetime, pathlib

SCHEMA_HINT = """Return ONLY a JSON array. Each item:
{"company": str,            # business name, or "<place> facility (via <source>)" if unnamed
 "signal_type": str,        # one of: expansion, capital_investment, grant_award, hiring_cnc,
                            #         selling_equipment, auction_closure, funding_program, other
 "region": str,             # ON, QC, BC, AB, MB, SK, ATL or CA
 "date": "YYYY-MM-DD",      # publish/event date; today's date if unknown
 "summary": str,            # one factual sentence, include $ amounts / sq ft / machine brands if stated
 "url": str}                # source link
Rules: only real findings from search results, no invention; dedupe; skip items older than 90 days."""


def _legacy_prompt(cfg, today):
    return (
        f"Today is {today}. You are a lead-generation researcher for industrial CNC woodworking "
        f"machinery sales in Canada. Research each topic below with web search and extract buying "
        f"signals from Canadian wood-product businesses.\n\nTopics:\n"
        + "\n".join(f"- {q}" for q in cfg["queries"])
        + "\n\n" + SCHEMA_HINT
    )


def build_prompt(cfg, today=None, base_dir="."):
    """
    Return (prompt, registry_or_None, plan) for this config.

    Three paths, newest first:

      1. Source database (preferred, A1/A4/A6). `search_registry` in the config
         names sources/registry.yaml. radar/search.py picks the exact sources for
         this date, expands their query patterns, and the prompt names only those.
         `plan` carries the selected sources and queries so the caller can write a
         run manifest.
      2. Legacy per-market registry. `source_registry` names the older
         category-nested file; radar/sources.py builds the prompt as before.
      3. Inline queries. The original Canada setup, kept working.
    """
    today = today or datetime.date.today().isoformat()

    reg_path = cfg.get("search_registry")
    if reg_path:
        from . import search as search_mod
        registry = search_mod.load(pathlib.Path(base_dir) / reg_path)
        srcs = search_mod.select(registry, cfg, today)
        queries = search_mod.expand(srcs, cfg, today)
        prompt = search_mod.build_prompt(registry, cfg, today, srcs, queries)
        return prompt, registry, {"sources": srcs, "queries": queries,
                                  "engine": "search"}

    reg_path = cfg.get("source_registry")
    if reg_path:
        from . import sources as src_mod
        registry = src_mod.load_registry(pathlib.Path(base_dir) / reg_path)
        return src_mod.build_prompt(registry, cfg, today), registry, {"engine": "sources"}

    return _legacy_prompt(cfg, today), None, {"engine": "legacy"}


def collect(cfg, out_dir="data", base_dir="."):
    import anthropic
    client = anthropic.Anthropic()  # needs ANTHROPIC_API_KEY
    today = datetime.date.today().isoformat()

    prompt, registry, plan = build_prompt(cfg, today, base_dir)

    # ---------------------------------------------------------------- fetch
    # Retrieve the `access: fetch` sources before asking the model anything.
    # The model's search tool surfaces what is well indexed, which skews older;
    # a source's own listing page is current by definition. A live run that
    # relied on search alone returned four companies, all already reported and
    # none newer than six weeks, on a day when the listings carried five new ones.
    harvest_block = ""
    if plan.get("engine") == "search" and cfg.get("fetch_sources", True):
        from . import fetcher
        print("collect: fetching source listings directly...")
        items, fetch_report = fetcher.harvest(plan["sources"],
                                              within_days=int(cfg.get("fetch_window_days", 45)))
        ok = sum(1 for r in fetch_report if r["ok"])
        print(f"collect: {len(items)} recent items from {ok}/{len(fetch_report)} "
              f"fetchable sources")
        harvest_block = fetcher.as_prompt_block(items)
        plan["harvested"] = items
        plan["fetch_report"] = fetch_report

    if plan.get("engine") == "search":
        from . import search as search_mod
        print(f"collect: {len(plan['sources'])} sources, {len(plan['queries'])} queries, "
              f"registry {search_mod.registry_fingerprint(registry)}, "
              f"tiers {','.join(sorted(search_mod.active_tiers(today)))}")
        # List the queries before the call rather than after. The API call is a
        # single blocking request that can take over a minute, during which
        # nothing is printed and the run looks hung - especially in the console's
        # Run page, where a silent log reads as a crash. Showing what it is about
        # to search also makes the run auditable as it happens, not just in the
        # manifest afterwards.
        queries: list[dict] = plan["queries"]        # annotated: plan is untyped,
        for i, q in enumerate(queries, 1):           # so q looked like a str
            print(f"  [{i:>2}/{len(queries)}] {q['source_name'][:34]:<36} "
                  f"{q['query'][:84]}")
        print(f"collect: searching... (one API call, {len(plan['queries'])} searches, "
              f"typically 30-90s)")

    _t0 = datetime.datetime.now()
    resp = client.messages.create(
        model=cfg.get("model", "claude-sonnet-5"),
        max_tokens=8000,
        tools=[{"type": "web_search_20250305", "name": "web_search",
                "max_uses": int(cfg.get("max_searches_per_run", 12))}],
        messages=[{"role": "user", "content": prompt + harvest_block}],
    )
    _secs = (datetime.datetime.now() - _t0).total_seconds()
    print(f"collect: model returned after {_secs:.0f}s")
    # `resp.content` is a union of a dozen block types and only TextBlock carries
    # `.text`. Narrowing on the literal `.type` discriminator lets a type checker
    # prove that, which `getattr(b, "type", "")` could not - it behaved correctly
    # at runtime but produced eleven spurious warnings in any typed editor.
    text = "".join(b.text for b in resp.content if b.type == "text")
    m = re.search(r"\[.*\]", text, re.DOTALL)
    if not m:
        raise RuntimeError(f"No JSON array in model output:\n{text[:500]}")
    signals = json.loads(m.group(0))

    rejected = []
    if registry is not None and plan.get("engine") == "sources":
        from . import sources as src_mod
        signals, rejected = src_mod.filter_signals(signals, registry, cfg)
    elif registry is not None and plan.get("engine") == "search":
        from . import sources as src_mod
        # The new registry is flat, so hand the validator a shape it understands.
        shim = {"categories": {"all": {"sources": [
            {"name": s["name"], "url": s.get("url", "")} for s in registry["sources"]]}}}
        signals, rejected = src_mod.filter_signals(signals, shim, cfg)

    out = pathlib.Path(out_dir)
    out.mkdir(exist_ok=True)
    mkt = cfg.get("market") or "CA"
    slug = "" if mkt == "CA" else f"-{mkt.lower()}"
    path = out / f"signals-{today}{slug}.json"
    path.write_text(json.dumps(signals, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"collect: {len(signals)} signals -> {path}")

    if rejected:
        rpath = out / f"signals-{today}{slug}-rejected.json"
        rpath.write_text(json.dumps(rejected, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"collect: {len(rejected)} rejected -> {rpath}")
        for r in rejected[:5]:
            print(f"    - {str(r.get('company'))[:45]:<45} {r['_rejected']}")

    # Does the cited page actually name the company? One collected row linked a
    # mass-timber company's headline to a transformer-insulation plant's article
    # and reached the top of a report. Checked here rather than in
    # validate_signal() because it does network I/O.
    if cfg.get("check_citations", True) and signals:
        from . import citations
        print("collect: verifying citations...")
        signals, bad = citations.check(signals)
        if bad:
            print(f"collect: {len(bad)} signal(s) REJECTED - cited page does not "
                  f"name the company:")
            for b in bad:
                print(f"    {b.get('company','?')[:44]:<46} {b.get('url','')[:60]}")

    # Run manifest + per-source yield: the audit trail and the feedback loop.
    if plan.get("engine") == "search":
        from . import search as search_mod
        from . import yield_tracker
        mpath, _ = search_mod.manifest(registry, cfg, today, plan["sources"],
                                       plan["queries"], signals, out_dir=out_dir)
        print(f"collect: manifest -> {mpath}")
        changed = yield_tracker.record(registry, plan["sources"], signals, today)
        if changed:
            print(f"collect: yield updated for {changed} sources")

    return signals
