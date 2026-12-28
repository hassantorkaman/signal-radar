"""
Deterministic source selection, query expansion and run manifests.

The problem
-----------
The collector used to send six free-text topics and let the model decide where to
look. Two runs a week apart would read different websites and there was no record
of which. That makes week-to-week comparison meaningless and makes the governance
claim in the review pre-read - "the system reads an approved list of sources" -
something we could not actually demonstrate.

What this module does
---------------------
    select(registry, cfg, run_date)   -> the exact sources this run will query
    expand(sources, cfg, run_date)    -> the exact queries, in order
    build_prompt(...)                 -> a prompt naming only those sources
    manifest(...)                     -> the record of what ran

Determinism
-----------
Everything is a pure function of (registry contents, config, run date). No
randomness, no clock reads beyond the date passed in, no dict-ordering
dependence - every sort has an `id` tie-break. The same date against the same
registry produces byte-identical queries, which is test case 1 in
tests/test_search.py.

Rotation
--------
70 sources today; wood + glass + stone across two countries will be 300+. They
cannot all be queried weekly inside any sane search budget, and most Tier C
sources publish a few times a year.

    Tier A   every run
    Tier B   alternate runs      (even ISO week)
    Tier C   monthly             (ISO week where week % 4 == 1)

Tier is derived from the date rather than from a stored counter on purpose: a
counter would drift if a run were missed or repeated, and re-running a past date
has to reproduce that date's selection exactly.

Access ordering
---------------
fetch > api > search. `fetch` and `api` return the same thing every time by
construction; `search` asks an engine to decide what we see. Ordering this way
spends the deterministic part of the budget first, and moving any source off
`search` is a permanent upgrade to reproducibility.
"""
import datetime, hashlib, json, pathlib

import yaml

DEFAULT_REGISTRY = "sources/registry.yaml"
ACCESS_RANK = {"fetch": 0, "api": 1, "search": 2}
TIER_RANK = {"A": 0, "B": 1, "C": 2}


# --------------------------------------------------------------------- loading

def load(path=DEFAULT_REGISTRY):
    p = pathlib.Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"source registry not found: {p}\n"
            f"build it with:  python3 migrate_registry.py --write")
    reg = yaml.safe_load(p.read_text(encoding="utf-8"))
    reg["_path"] = str(p)
    reg.setdefault("sources", [])
    reg.setdefault("industries", {})
    return reg


def registry_fingerprint(registry):
    """
    Short hash over the approved source set.

    Goes into every manifest so a run can be tied to the exact source list that
    produced it. If two runs disagree and their fingerprints differ, the registry
    changed between them - which is the first thing worth knowing.
    """
    payload = json.dumps(
        [{k: s.get(k) for k in ("id", "domain", "status", "tier", "access", "queries")}
         for s in sorted(registry["sources"], key=lambda x: x["id"])],
        sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


# ------------------------------------------------------------------- selection

def active_tiers(run_date):
    """Which tiers run on this date. Pure function of the date."""
    d = datetime.date.fromisoformat(str(run_date)[:10])
    week = d.isocalendar()[1]
    tiers = {"A"}
    if week % 2 == 0:
        tiers.add("B")
    if week % 4 == 1:
        tiers.add("C")
    return tiers


def enabled_industries(registry, cfg):
    """Industries to cover: config override, else whatever the registry enables."""
    want = cfg.get("industries")
    if want:
        return [i for i in want]
    return [name for name, spec in (registry.get("industries") or {}).items()
            if spec.get("enabled")]


def _yield_rate(src):
    y = src.get("yield") or {}
    runs = int(y.get("runs") or 0)
    if runs == 0:
        return -1.0          # never queried: ahead of proven-empty, behind proven-good
    return (int(y.get("signals") or 0)) / runs


DEFAULT_RANK = 50


def _rank(src):
    """
    Hand-set prior on a source's value, lower first. Default 50.

    This exists because a cold registry has no yield data, so every source ties
    and the order collapses to alphabetical - which on the first run cut
    `us-state-governor-and-economic-development-newsrooms` from both the US and NC
    budgets. That is the single highest-yield US source in the registry: it is
    what surfaced Clearspan Doors ($120M, 400 jobs, NC) and Oakbend Lumber ($7.4M, VA) after
    three US runs had returned nothing, because US woodworking projects sit below
    national trade-press threshold and live in state announcements instead.

    Losing it to an alphabetical tie-break would have quietly reproduced the exact
    failure it was added to fix. Yield tracking will take over as runs accumulate;
    until then this carries what we already learned the hard way.
    """
    return int(src.get("rank", DEFAULT_RANK))


def select(registry, cfg, run_date, ignore_rotation=False):
    """
    The exact sources this run queries.

    Filters: status approved, country matches the market, industry overlaps the
    enabled set, region matches when the config names one (config-nc.yaml sets
    regions: [NC], so a Georgia-only source is skipped), tier is active today.

    Orders: access rank, then yield rate descending, then tier, then id. The id
    tie-break is what makes the order stable rather than dict-insertion order.
    """
    country = (cfg.get("country") or
               ("US" if (cfg.get("market") or "CA") != "CA" else "CA"))
    regions = set(cfg.get("regions_filter") or [])
    inds = set(enabled_industries(registry, cfg))
    tiers = {"A", "B", "C"} if ignore_rotation else active_tiers(run_date)

    picked = []
    for s in registry["sources"]:
        if s.get("status") != "approved":
            continue
        if country not in (s.get("countries") or []):
            continue
        if inds and not (set(s.get("industries") or []) & inds):
            continue
        if regions:
            sr = set(s.get("regions") or [])
            if sr and not (sr & regions):
                continue          # empty sr = national, always kept
        if s.get("tier", "B") not in tiers:
            continue
        picked.append(s)

    # Order: proven yield first, then the hand-set prior, then access determinism,
    # then tier, then id. Yield leads because a source that has actually produced
    # signals beats any prior about one that hasn't; rank breaks the tie while the
    # registry is still cold. The id tie-break is what makes this stable rather
    # than dependent on file order.
    picked.sort(key=lambda s: (-_yield_rate(s),
                               _rank(s),
                               ACCESS_RANK.get(s.get("access", "search"), 2),
                               TIER_RANK.get(s.get("tier", "B"), 1),
                               s["id"]))
    return picked


# ------------------------------------------------------------ query expansion

# Fallback query templates by category, used when a source carries none of its
# own. Without these the budget silently under-fills: on the first US run only 4
# of 43 selected sources had query patterns, so 12 of a 20-query budget went
# unused and USAspending, SEC EDGAR and the state newsrooms - the highest-value
# sources in the registry - contributed nothing at all.
CATEGORY_QUERY_TEMPLATES = {
    "federal_funding": [
        "{name}: grant or contribution awarded to a {industry} manufacturer{in_region}",
    ],
    "state_funding": [
        "{name}: incentive, grant or loan awarded to a {industry} manufacturer{in_region}",
    ],
    "facility_announcements": [
        "{name}: new plant, expansion or facility investment by a {industry} "
        "manufacturer{in_region}",
    ],
    "public_datasets": [
        "{name}: recent awards or filings involving {industry} products "
        "manufacturers{in_region}",
    ],
    "environmental_permits": [
        "{name}: air or wastewater permit application by a {industry} "
        "manufacturing facility{in_region}",
    ],
    "industry_press": [
        "{name}: {industry} manufacturer expansion, capital investment or new "
        "equipment{in_region}",
    ],
    "reshoring": [
        "{name}: {industry} production reshored to domestic plants{in_region}",
    ],
    "hiring": [
        "{name}: employers hiring CNC operators or machine operators in "
        "{industry} manufacturing{in_region}",
    ],
    "auctions_and_used_equipment": [
        "{name}: {industry} plant liquidation or machinery auction{in_region} - "
        "list the machine brands in the lots",
    ],
    "distress": [
        "{name}: layoff or closure notice at a {industry} manufacturing "
        "plant{in_region}",
    ],
    "customs_import_records": [
        "{name}: US importers of {industry}working machinery{in_region}",
    ],
    "associations_and_events": [
        "{name}: trade show dates, exhibitor list or industry survey for the "
        "{industry} sector{in_region}",
    ],
}

# Region names for placeholder substitution. Query patterns carried over from the
# US registry contain literal "[state]" - the M17 finding was written down as a
# template and never expanded, so the model was being sent the word "[state]".
REGION_NAMES = {
    "ON": "Ontario", "QC": "Quebec", "BC": "British Columbia", "AB": "Alberta",
    "MB": "Manitoba", "SK": "Saskatchewan", "ATL": "Atlantic Canada",
    "CA": "Canada", "US": "the United States",
    "NC": "North Carolina", "SC": "South Carolina", "VA": "Virginia",
    "GA": "Georgia", "TX": "Texas", "IN": "Indiana", "PA": "Pennsylvania",
    "OH": "Ohio", "TN": "Tennessee", "KY": "Kentucky", "MI": "Michigan",
    "WI": "Wisconsin", "MN": "Minnesota", "CA-US": "California",
}


def _region_phrase(src, cfg):
    """
    What region to name in a query, and how.

    Order of preference: the config's own region filter (config-nc.yaml asks for
    NC only), then the source's own regions, then nothing - a national source
    queried without a region term returns more, not less.
    """
    want = [r for r in (cfg.get("regions_filter") or []) if r]
    if want:
        names = [REGION_NAMES.get(r, r) for r in want]
    else:
        sr = [r for r in (src.get("regions") or []) if r]
        if not sr or len(sr) > 4:
            return "", ""
        names = [REGION_NAMES.get(r, r) for r in sr]
    joined = " or ".join(names)
    return joined, f" in {joined}"


def _fill(text, src, cfg, industry):
    """Substitute placeholders in a query pattern. Leaves nothing bracketed."""
    region, in_region = _region_phrase(src, cfg)
    out = str(text)
    out = out.replace("{name}", src.get("name", ""))
    out = out.replace("{industry}", industry)
    out = out.replace("{in_region}", in_region)
    out = out.replace("{region}", region or "nationally")
    # Legacy square-bracket placeholders from the hand-written US registry.
    out = out.replace("[state]", region or "each state")
    out = out.replace("[wood products | cabinet | furniture | millwork]",
                      f"{industry} products, cabinet, furniture or millwork")
    out = " ".join(out.split())

    # When the config scopes the run to a region but the pattern never mentions
    # one, say it anyway. The top-ranked NC query was the state-newsroom pattern,
    # which carries a bracketed industry list but no region placeholder - so the
    # "North Carolina only" run was sending a nationwide query as its single most
    # important search.
    if region and region.lower() not in out.lower():
        out = f"{out} in {region}"
    return out


def source_queries(src, cfg, industry):
    """This source's query patterns, filled in - its own, or the category fallback."""
    own = [q for q in (src.get("queries") or []) if str(q).strip()]
    if own:
        return [_fill(q, src, cfg, industry) for q in own]
    tpl = CATEGORY_QUERY_TEMPLATES.get(src.get("category", ""))
    if not tpl:
        return [_fill("{name}: {industry} manufacturer buying signals{in_region}",
                      src, cfg, industry)]
    return [_fill(t, src, cfg, industry) for t in tpl]


def expand(sources, cfg, run_date, budget=None):
    """
    Turn selected sources into a flat, ordered, budgeted query list.

    Each entry is {source_id, source_name, domain, access, tier, query}. The
    query text carries the run window explicitly, so the model is told what
    "recent" means rather than left to guess - part of why three US runs came
    back empty was that "recent" drifted between runs.

    Two fairness rules, both there because of observed failures:

      per_source_cap   No source may contribute more than this many queries
                       (default 2). Indeed carries four hiring patterns and, left
                       uncapped, took half the US budget for the weakest signal
                       type in the model while USAspending got nothing.

      round-robin      Queries are taken in passes - every source's first query
                       before any source's second. A tight budget then buys
                       breadth across sources rather than depth on one.
    """
    budget = int(budget if budget is not None else cfg.get("max_searches_per_run", 12))
    cap = int((cfg.get("search") or {}).get("per_source_cap", 2))
    lookback = int(cfg.get("lookback_days", 90))
    inds = enabled_industries_cfg(cfg)
    d = datetime.date.fromisoformat(str(run_date)[:10])
    window = (f"published between {(d - datetime.timedelta(days=lookback)).isoformat()}"
              f" and {d.isoformat()}")

    # Build each source's capped query list first, then interleave.
    per_source = []
    for s in sources:
        ind = next((i for i in inds if i in (s.get("industries") or [])), inds[0] if inds else "wood")
        qs = source_queries(s, cfg, ind)[:cap]
        per_source.append((s, qs))

    out = []
    for depth in range(cap):
        for s, qs in per_source:
            if len(out) >= budget:
                return out
            if depth < len(qs):
                out.append({
                    "source_id": s["id"],
                    "source_name": s["name"],
                    "domain": s.get("domain", ""),
                    "access": s.get("access", "search"),
                    "tier": s.get("tier", "B"),
                    "query": f"{qs[depth]} ({window})",
                })
    return out


def enabled_industries_cfg(cfg):
    """Industries from the config alone - used where the registry isn't to hand."""
    return list(cfg.get("industries") or ["wood"])


# ---------------------------------------------------------------------- prompt

def _source_block(sources):
    lines = []
    by_cat = {}
    for s in sources:
        by_cat.setdefault(s.get("category", "other"), []).append(s)
    for cat in sorted(by_cat):
        lines.append(f"\n  {cat.replace('_', ' ').upper()}")
        for s in sorted(by_cat[cat], key=lambda x: x["id"]):
            lines.append(f"    - {s['name']}  <{s.get('url','')}>"
                         f"   [{s.get('access')}, tier {s.get('tier')}]")
            if s.get("look_for"):
                lines.append(f"        look for: {s['look_for']}")
            if s.get("notes"):
                lines.append(f"        note: {s['notes']}")
    return "\n".join(lines)


def build_prompt(registry, cfg, run_date, sources=None, queries=None):
    """The research prompt for one run, naming only the selected sources."""
    sources = sources if sources is not None else select(registry, cfg, run_date)
    queries = queries if queries is not None else expand(sources, cfg, run_date)

    market = cfg.get("market") or "CA"
    market_name = {"CA": "Canadian", "US": "United States",
                   "NC": "North Carolina"}.get(market, market)
    inds = enabled_industries(registry, cfg)
    lookback = int(cfg.get("lookback_days", 90))
    types = ", ".join(cfg.get("signal_weights", {}).keys())
    fits = ", ".join(cfg.get("company_fit", {}).keys()) or "manufacturer, distributor, unknown"
    regions = ", ".join(cfg.get("regions", {}).get("boosts", {}).keys())
    brands = registry.get("brands") or {}
    naics = []
    for i in inds:
        spec = (registry.get("industries") or {}).get(i) or {}
        if spec.get("naics"):
            naics.append(f"  {i}: {', '.join(spec['naics'])}")

    numbered = "\n".join(
        f"  {n}. [{q['source_name']}] {q['query']}" for n, q in enumerate(queries, 1))

    return f"""Today is {run_date}.

ROLE
You are a research analyst for a company that sells industrial CNC woodworking
machinery - panel saws, CNC routers, edgebanders, sanders and automated
production cells - to {market_name} manufacturers.

Your job is to find PUBLIC, VERIFIABLE evidence that a specific named company is
likely to be planning an equipment investment. You are not summarising the
industry and you are not writing marketing copy. You are producing a list a
salesperson will act on, and every row will be checked.

INDUSTRIES IN SCOPE: {', '.join(inds)}
NAICS
{chr(10).join(naics) if naics else '  (none configured)'}

SOURCES - work only from these {len(sources)} sources
{_source_block(sources)}

QUERIES - run each of these {len(queries)}, in this order
{numbered}

MACHINE BRAND INTELLIGENCE
  Our own group's brands: {', '.join(brands.get('own') or []) or 'n/a'}
    One of these in an auction or used-equipment listing is an existing install
    base changing hands - record it as the vendor_install_base.
  Competitor brands: {', '.join(brands.get('competitor') or []) or 'n/a'}
    One of these at auction, or in a shop being re-equipped, is a displacement
    opportunity - record it as competitor_install_base and name the brand.

HARD RULES
  1. Every finding must come from a search result you actually retrieved from one
     of the sources above. Never invent a company, figure, date or URL. If you
     cannot verify it, leave it out. A short accurate list beats a long one.
  2. CHECK THE DATE ON THE PAGE, not the date the search engine implies. Search
     results routinely surface old announcements as if current. Three separate
     traps have already been caught this way - a 2022 award, a 2024 closure and a
     mis-stated 2026 date - all of which looked current in search results. If the
     page itself does not carry a date you can read, omit the finding.
  3. Only items dated within the last {lookback} days.
  4. One row per distinct public event. Two genuinely separate events for one
     company means two rows. Never split one event into two rows, and never merge
     two companies into one row.
  5. NO PERSONAL INFORMATION. Company-level facts only. If a source names an
     individual, write "the company's general manager said" - never the name.
  6. Prefer government records and award databases over company press releases.
     A funding body confirming an award is stronger than a company announcing it.
     Set confidence honestly: most real findings are "medium".
  7. Deduplicate across sources. One award reported by three outlets is ONE
     finding - cite the most authoritative URL.
  8. Link to the specific page, never a homepage or a search-results page.
  9. If a query genuinely produced nothing, return nothing for it. An empty
     result is a valid, useful answer. Do not pad the list.

JUDGING company_type - this materially changes the score
  manufacturer / millwork_shop / furniture_maker / cabinet_maker
      the business MACHINES material. This is the actual customer.
  component_producer
      makes parts or panels for others.
  distributor / supplier
      SELLS to our customers - hardware, components, software, machinery. Scores
      0.35x. A hardware distributor sat at the top of the Canadian report as a
      HOT lead for three weeks before this field existed.
  association / government
      context only, never a lead. Scores 0.15x.

OUTPUT - return ONLY a JSON array, no prose before or after.
Each element:
{{
  "company":      str,   # legal or trading name. For an unnamed site, use
                         # "<city, ST> facility (via <source>)". Do NOT create
                         # aggregate rows like "CNC roles, various" - there is
                         # nobody to research and the validator cannot check them.
  "signal_type":  str,   # exactly one of: {types}
  "company_type": str,   # exactly one of: {fits}
  "region":       str,   # one of: {regions}
  "date":         str,   # YYYY-MM-DD, the publication or event date, whichever is
                         # earlier and verifiable. Never guess to look fresh.
  "summary":      str,   # ONE factual sentence. Include dollar amounts, square
                         # footage, job counts, machine brands and programme names
                         # exactly as the source states them.
  "url":          str,   # direct link to the specific page
  "source_id":    str,   # the id of the source above that produced this
  "confidence":   str    # high = government record/award database/filing
                         # medium = independent trade-press reporting
                         # low = company self-issued press release only
}}

Return the JSON array now."""


# -------------------------------------------------------------------- manifest

def manifest(registry, cfg, run_date, sources, queries, signals=None,
             out_dir="data"):
    """
    Write the record of what this run actually did.

    This is the artefact that makes the allowlist claim demonstrable to IT rather
    than asserted: registry fingerprint, every source queried, every query
    string, and - once collection has run - which sources produced signals.
    """
    got = {}
    for s in (signals or []):
        sid = s.get("source_id")
        if sid:
            got[sid] = got.get(sid, 0) + 1

    payload = {
        "run_date": str(run_date),
        "market": cfg.get("market") or "CA",
        "config": cfg.get("_config_path", "config.yaml"),
        "registry": registry.get("_path"),
        "registry_version": registry.get("version"),
        "registry_fingerprint": registry_fingerprint(registry),
        "industries": enabled_industries(registry, cfg),
        "active_tiers": sorted(active_tiers(run_date)),
        "lookback_days": int(cfg.get("lookback_days", 90)),
        "search_budget": int(cfg.get("max_searches_per_run", 12)),
        "sources_queried": [
            {"id": s["id"], "name": s["name"], "domain": s.get("domain"),
             "access": s.get("access"), "tier": s.get("tier"),
             "signals_produced": got.get(s["id"], 0)}
            for s in sources],
        "queries": [q["query"] for q in queries],
        "signals_collected": len(signals) if signals is not None else None,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    mkt = cfg.get("market") or "CA"
    slug = "" if mkt == "CA" else f"-{mkt.lower()}"
    if cfg.get("_label"):
        slug = f"{slug}-{cfg['_label']}"
    path = out / f"manifest-{run_date}{slug}.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path, payload


def describe(registry, cfg, run_date):
    """Human-readable summary of what a run WOULD do. Backs `run.py --plan`."""
    srcs = select(registry, cfg, run_date)
    qs = expand(srcs, cfg, run_date)
    lines = [
        f"run date        {run_date}",
        f"market          {cfg.get('market') or 'CA'}",
        f"industries      {', '.join(enabled_industries(registry, cfg))}",
        f"registry        {registry.get('_path')}  v{registry.get('version')}  "
        f"fingerprint {registry_fingerprint(registry)}",
        f"active tiers    {', '.join(sorted(active_tiers(run_date)))}"
        f"   (ISO week {datetime.date.fromisoformat(str(run_date)[:10]).isocalendar()[1]})",
        f"sources         {len(srcs)} selected of "
        f"{sum(1 for s in registry['sources'] if s.get('status') == 'approved')} approved",
        f"queries         {len(qs)} of budget {cfg.get('max_searches_per_run', 12)}",
        "",
        f"{'#':<4}{'SOURCE':<42}{'ACC':<7}{'T':<3}{'YIELD':<8}QUERY",
        "-" * 118,
    ]
    for n, q in enumerate(qs, 1):
        src = next(s for s in srcs if s["id"] == q["source_id"])
        y = src.get("yield") or {}
        yt = f"{y.get('signals', 0)}/{y.get('runs', 0)}" if y.get("runs") else "-"
        lines.append(f"{n:<4}{q['source_name'][:41]:<42}{q['access']:<7}"
                     f"{q['tier']:<3}{yt:<8}{q['query'][:58]}")
    unused = [s for s in srcs if not any(q["source_id"] == s["id"] for q in qs)]
    if unused:
        lines.append("")
        lines.append(f"{len(unused)} selected sources did not fit the budget "
                     f"(lowest access rank / yield first to be cut):")
        for s in unused[:12]:
            lines.append(f"    {s['id']:<40} {s.get('access'):<7} tier {s.get('tier')}")
    return "\n".join(lines)
