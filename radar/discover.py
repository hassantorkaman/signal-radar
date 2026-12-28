"""
Source discovery and the candidate approval queue (A2, A5, A8, A10, M2, M8).

Separation of concerns
----------------------
Discovery and collection are deliberately two modules on two cadences:

    discovery   monthly   - finds new SOURCES
    collection  weekly    - finds new SIGNALS from approved sources

Mixed together, the source set would change every week, which is precisely the
drift that A6 ("a coherent, repeatable search every run") exists to remove. The
Windows Update model: scheduled and automatic, with a manual "check now".

The candidate queue
-------------------
Discovery never adds a live source. Everything it finds is written with
status: candidate, and weekly runs read status: approved only - so a candidate is
inert until a human approves it. Two reasons, and the second is the one that
matters:

  1. Reproducibility. If discovery could promote its own finds, the source set
     would change without anyone deciding it should.
  2. The review pre-read commits to two-person sign-off on new sources. An
     auto-promoting discovery module would make that commitment false.

    python3 run.py --discover --now        # look now, queue what you find
    python3 run.py --review-sources        # walk the queue, decide each one
    python3 run.py --approve ca-xyz,us-abc # approve by id
    python3 run.py --approve all           # approve everything queued
    python3 run.py --reject us-junk        # reject (kept on file as rejected)

P3 is still open: whether .gov / .gc.ca domains should auto-promote to cut the
review burden. The switch is here and OFF. Turning it on is a one-line config
change, and until it is on, the sign-off commitment holds without qualification.

The quality gate (M8)
---------------------
Unbounded discovery finds SEO farms, dead association pages and directory sites.
A candidate must plausibly publish DATED, NAMED, COMPANY-LEVEL items - that is
the whole test. A page of industry statistics fails it: it describes a sector and
names nobody, so it can never produce a lead a salesperson can call.
"""
import datetime, json, pathlib, re, sys
from urllib.parse import urlparse

import yaml

from . import search as search_mod
from . import yield_tracker

DEFAULT_INTERVAL_DAYS = 30
STATE_PATH = "data/discovery-state.json"

GOV_SUFFIXES = (".gov", ".gc.ca", ".canada.ca", ".ontario.ca", ".quebec.ca",
                ".gov.bc.ca", ".alberta.ca", ".saskatchewan.ca", ".gov.mb.ca")

CATEGORIES = [
    "federal_funding", "state_funding", "facility_announcements",
    "industry_press", "associations_and_events", "hiring",
    "auctions_and_used_equipment", "distress", "environmental_permits",
    "public_datasets", "reshoring", "customs_import_records",
]


# ------------------------------------------------------------------- scheduling

def _state(path=STATE_PATH):
    p = pathlib.Path(path)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {"last_run": None, "runs": []}


def _save_state(st, path=STATE_PATH):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=2), encoding="utf-8")


def due(cfg, as_of=None, path=STATE_PATH):
    """Is a monthly discovery run due? Returns (bool, reason)."""
    conf = cfg.get("discovery") or {}
    interval = int(conf.get("interval_days", DEFAULT_INTERVAL_DAYS))
    today = datetime.date.fromisoformat(str(as_of or datetime.date.today())[:10])
    st = _state(path)
    last = st.get("last_run")
    if not last:
        return True, "never run"
    age = (today - datetime.date.fromisoformat(last[:10])).days
    if age >= interval:
        return True, f"last run {last}, {age} days ago (interval {interval})"
    return False, f"last run {last}, {age} days ago - next due in {interval - age} days"


# ----------------------------------------------------------------- quality gate

def gate(cand):
    """
    Does this candidate plausibly publish dated, named, company-level items?

    Returns (ok, reason). Rejects are kept with the reason so the gate itself can
    be reviewed - a gate nobody can audit is just a filter that loses things.
    """
    url = str(cand.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return False, "no usable URL"
    host = urlparse(url).netloc.lower()
    if not host or "." not in host:
        return False, "URL has no host"

    if not cand.get("name"):
        return False, "no name"
    if cand.get("category") not in CATEGORIES:
        return False, f"category '{cand.get('category')}' not recognised"
    if not (cand.get("signal_types") or []):
        return False, "names no signal type it could evidence"

    if not cand.get("publishes_dated_items"):
        return False, "does not publish dated items - cannot date a signal from it"
    if not cand.get("names_companies"):
        return False, ("aggregate or statistical source - names no companies, so it "
                       "can never produce a callable lead")

    # Match on host boundaries, never as a substring. A plain `"x.com" in host`
    # check rejected "investwindsoressex.com" - a legitimate municipal development
    # agency - because the host happens to CONTAIN "x.com". Domains have
    # structure; compare labels, not characters.
    blocked = ("pinterest.com", "facebook.com", "twitter.com", "x.com",
               "reddit.com", "youtube.com", "wikipedia.org", "linkedin.com",
               "instagram.com", "tiktok.com", "medium.com", "quora.com")
    if any(host == b or host.endswith("." + b) for b in blocked):
        return False, f"social or wiki host ({host})"
    if re.search(r"(directory|listicle|top-?\d+-?best|coupon|seo)", url, re.I):
        return False, "looks like a directory or content-farm URL"
    return True, ""


def is_gov(url):
    host = urlparse(str(url or "")).netloc.lower()
    return any(host.endswith(s) or s.strip(".") == host for s in GOV_SUFFIXES)


# ---------------------------------------------------------------------- prompt

def build_prompt(registry, cfg, as_of):
    """Ask for NEW sources, telling the model exactly what we already hold."""
    country = (cfg.get("country") or
               ("US" if (cfg.get("market") or "CA") != "CA" else "CA"))
    inds = [n for n, s in (registry.get("industries") or {}).items() if s.get("enabled")]
    have = sorted({s.get("domain") for s in registry["sources"]
                   if s.get("domain") and country in (s.get("countries") or [])})
    kw = []
    for i in inds:
        spec = (registry.get("industries") or {}).get(i) or {}
        if spec.get("keywords"):
            kw.append(f"  {i}: {', '.join(spec['keywords'])}")

    return f"""Today is {as_of}.

TASK
Find WEBSITES that could serve as recurring weekly sources of buying signals for
a company selling industrial CNC machinery to {country} manufacturers in these
industries: {', '.join(inds)}.

You are NOT looking for companies, leads or news stories. You are looking for
SOURCES - sites that publish a stream of dated, company-level announcements we
could check every week.

INDUSTRY KEYWORDS
{chr(10).join(kw) if kw else '  (none configured)'}

CATEGORIES WORTH FINDING
{chr(10).join('  - ' + c.replace('_', ' ') for c in CATEGORIES)}

ALREADY IN THE DATABASE - do not return any of these {len(have)} domains
{', '.join(have)}

WHAT MAKES A USABLE SOURCE - all four must hold
  1. It publishes DATED items. If we cannot read a date off the page, we cannot
     tell a current award from a 2022 one. This has caught us three times.
  2. It NAMES COMPANIES. A page of sector statistics describes an industry and
     names nobody, so it can never produce a lead anyone can call. Reject those.
  3. It publishes REPEATEDLY - at minimum a few times a year. A one-off report is
     not a source.
  4. It is PUBLICLY accessible without a paid subscription. Note it if a paywall
     applies.

ESPECIALLY VALUABLE
  Government and quasi-government bodies that publish award recipients with
  amounts and stated purpose. When the purpose names "equipment" or
  "modernization", that is the strongest signal type we have. Provincial, state,
  regional and municipal development agencies all count - the most productive
  source found so far was state-level economic development newsrooms, which we
  missed for three runs because we were searching national trade press instead.

HARD RULES
  - Only sites you actually retrieved and looked at. Never invent a URL.
  - No social media, wikis, directories, listicles or content farms.
  - Be honest in your assessment. A wrong "yes" costs a human a review cycle and
    puts a dead source in the budget. An empty result is a fine answer.

OUTPUT - ONLY a JSON array, no prose.
Each element:
{{
  "name":                  str,   # the publication or body's real name
  "url":                   str,   # the listing or newsroom page, not the homepage
  "category":              str,   # one of the categories above
  "countries":             [str], # ["CA"] / ["US"] / both
  "regions":               [str], # province/state codes it covers; [] if national
  "industries":            [str], # of: {', '.join(inds)}
  "signal_types":          [str], # what it can evidence: expansion,
                                  # capital_investment, grant_award, hiring_cnc,
                                  # selling_equipment, auction_closure,
                                  # funding_program, other
  "publishes_dated_items": bool,  # can you read a date off individual items?
  "names_companies":       bool,  # does it name specific companies?
  "access":                str,   # "fetch" if one stable listing URL shows dated
                                  # items, "api" if it has a documented API,
                                  # else "search"
  "cadence":               str,   # roughly how often it publishes
  "paywall":               bool,
  "why":                   str,   # one sentence: what we would find here
  "example_item":          str    # URL of one real dated item you actually saw
}}

Return the JSON array now."""


# ------------------------------------------------------------------------- run

def run(cfg, force=False, as_of=None, registry_path=None, offline=None):
    """
    Look for new sources and queue them.

    Respects the monthly schedule unless force=True (`--now`). Writes finds as
    status: candidate. Nothing becomes live here.
    """
    as_of = str(as_of or datetime.date.today())[:10]
    ok, why = due(cfg, as_of)
    if not ok and not force:
        print(f"discovery not due: {why}")
        print("run it anyway with:  python3 run.py --discover --now")
        return 0
    print(f"discovery: {why}" if ok else f"discovery: forced ({why})")

    reg_path = registry_path or cfg.get("search_registry", "sources/registry.yaml")
    registry = search_mod.load(reg_path)

    if offline:
        found = json.loads(pathlib.Path(offline).read_text(encoding="utf-8"))
        print(f"discovery: {len(found)} candidates from {offline}")
    else:
        try:
            import anthropic
        except ImportError:
            print("discovery needs the anthropic package: pip install anthropic")
            return 1
        conf = cfg.get("discovery") or {}
        prompt = build_prompt(registry, cfg, as_of)
        resp = anthropic.Anthropic().messages.create(
            model=cfg.get("model", "claude-sonnet-5"),
            max_tokens=8000,
            tools=[{"type": "web_search_20250305", "name": "web_search",
                    "max_uses": int(conf.get("max_searches", 20))}],
            messages=[{"role": "user", "content": prompt}])
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        m = re.search(r"\[.*\]", text, re.DOTALL)
        if not m:
            print(f"discovery: no JSON array in the response\n{text[:400]}")
            return 1
        found = json.loads(m.group(0))
        print(f"discovery: {len(found)} candidates returned")

    existing_domains = {s.get("domain") for s in registry["sources"] if s.get("domain")}
    existing_ids = {s["id"] for s in registry["sources"]}

    auto_gov = bool((cfg.get("discovery") or {}).get("auto_promote_gov", False))
    added, promoted, dupes, rejects = [], [], [], []

    for cand in found:
        host = urlparse(str(cand.get("url") or "")).netloc.lower()
        host = host[4:] if host.startswith("www.") else host
        if host and host in existing_domains:
            dupes.append(cand.get("name") or host)
            continue

        good, why_not = gate(cand)
        if not good:
            rejects.append((cand.get("name") or host or "?", why_not))
            continue

        sid = _new_id(cand, existing_ids)
        entry = {
            "id": sid,
            "name": cand["name"],
            "url": cand["url"],
            "domain": host,
            "countries": cand.get("countries") or ["CA"],
            "regions": cand.get("regions") or [],
            "category": cand["category"],
            "industries": cand.get("industries") or ["wood"],
            "access": cand.get("access") or "search",
            "status": "candidate",
            "tier": "B",
            "rank": 50,
            "signal_types": cand.get("signal_types") or [],
            "queries": [],
            "look_for": " ".join(str(cand.get("why") or "").split()) or None,
            "notes": _cand_notes(cand),
            "found_by": "discovery",
            "found_on": as_of,
            "example_item": cand.get("example_item"),
            "yield": {"runs": 0, "signals": 0, "last_signal": None},
        }
        entry = {k: v for k, v in entry.items() if v not in (None, [], {})}

        if auto_gov and is_gov(cand["url"]):
            entry["status"] = "approved"
            entry["approved_by"] = "auto (government domain, P3 enabled)"
            entry["approved_on"] = as_of
            promoted.append(entry)
        else:
            added.append(entry)

        registry["sources"].append(entry)
        existing_ids.add(sid)
        existing_domains.add(host)

    registry["updated"] = as_of
    yield_tracker.save(registry, reg_path)

    st = _state()
    st["last_run"] = as_of
    st["runs"] = (st.get("runs") or []) + [{
        "date": as_of, "returned": len(found), "queued": len(added),
        "auto_promoted": len(promoted), "duplicates": len(dupes),
        "gate_rejected": len(rejects),
    }]
    _save_state(st)

    print()
    print(f"  queued for your review   {len(added)}")
    if promoted:
        print(f"  auto-promoted (.gov)     {len(promoted)}")
    print(f"  already in the database  {len(dupes)}")
    print(f"  failed the quality gate  {len(rejects)}")
    for name, w in rejects[:8]:
        print(f"      {name[:44]:<46}{w}")
    if added:
        print(f"\n{len(added)} candidates are inert until approved. Review them with:")
        print("    python3 run.py --review-sources")
    return 0


def _new_id(cand, existing):
    country = (cand.get("countries") or ["CA"])[0].lower()
    base = re.sub(r"[^a-z0-9]+", "-", str(cand.get("name", "")).lower()).strip("-")[:40]
    sid = f"{country}-{base}" or f"{country}-source"
    n = 2
    while sid in existing:
        sid = f"{country}-{base}-{n}"
        n += 1
    return sid


def _cand_notes(cand):
    bits = []
    if cand.get("cadence"):
        bits.append(f"publishes {cand['cadence']}")
    if cand.get("paywall"):
        bits.append("PAYWALLED")
    return "; ".join(bits) or None


# -------------------------------------------------------------- approval queue

def candidates(registry):
    return [s for s in registry["sources"] if s.get("status") == "candidate"]


def _show(c, n=None, total=None):
    head = f"[{n}/{total}] " if n else ""
    lines = [
        f"{head}{c['name']}",
        f"    id           {c['id']}",
        f"    url          {c.get('url')}",
        f"    category     {c.get('category')}    "
        f"industries: {', '.join(c.get('industries') or [])}",
        f"    coverage     {', '.join(c.get('countries') or [])}"
        f"{'  regions: ' + ', '.join(c['regions']) if c.get('regions') else '  (national)'}",
        f"    access       {c.get('access')}    signal types: "
        f"{', '.join(c.get('signal_types') or [])}",
    ]
    if c.get("look_for"):
        lines.append(f"    why          {c['look_for']}")
    if c.get("notes"):
        lines.append(f"    notes        {c['notes']}")
    if c.get("example_item"):
        lines.append(f"    example      {c['example_item']}")
    if is_gov(c.get("url")):
        lines.append("    ** government domain **")
    return "\n".join(lines)


def review(cfg, registry_path=None):
    """Walk the candidate queue interactively."""
    reg_path = registry_path or cfg.get("search_registry", "sources/registry.yaml")
    registry = search_mod.load(reg_path)
    queue = candidates(registry)
    if not queue:
        print("no candidate sources waiting.")
        print("find some with:  python3 run.py --discover --now")
        return 0

    print(f"{len(queue)} candidate sources awaiting approval.")
    print("For each: [a]pprove  [r]eject  [s]kip  [q]uit\n")

    approved = rejected = skipped = 0
    today = datetime.date.today().isoformat()
    for i, c in enumerate(queue, 1):
        print(_show(c, i, len(queue)))
        try:
            try:
                ans = input("    > ").strip().lower()
            except EOFError:
                # No interactive terminal - a test harness, a cron job, a pipe.
                # Approving a source needs a human, so stop rather than guess.
                print("\n    no input available; leaving the queue unchanged")
                break
        except (EOFError, KeyboardInterrupt):
            print("\n  stopped - nothing further changed.")
            break
        if ans.startswith("q"):
            print("  stopped.")
            break
        if ans.startswith("a"):
            c["status"] = "approved"
            c["approved_by"] = "hassan"
            c["approved_on"] = today
            approved += 1
            print("    approved - live from the next run\n")
        elif ans.startswith("r"):
            c["status"] = "rejected"
            c["rejected_on"] = today
            rejected += 1
            print("    rejected - kept on file so it is not re-suggested\n")
        else:
            skipped += 1
            print("    skipped - stays in the queue\n")

    yield_tracker.save(registry, reg_path)
    print(f"approved {approved}, rejected {rejected}, still queued {skipped}")
    return 0


def decide(cfg, approve=None, reject=None, registry_path=None):
    """Non-interactive approve/reject by id. `--approve all` takes the whole queue."""
    reg_path = registry_path or cfg.get("search_registry", "sources/registry.yaml")
    registry = search_mod.load(reg_path)
    queue = {c["id"]: c for c in candidates(registry)}
    today = datetime.date.today().isoformat()

    def ids(arg):
        if not arg:
            return []
        if arg.strip().lower() == "all":
            return list(queue)
        return [x.strip() for x in arg.split(",") if x.strip()]

    done = 0
    for sid in ids(approve):
        c = queue.get(sid)
        if not c:
            print(f"  not in the candidate queue: {sid}")
            continue
        c["status"] = "approved"
        c["approved_by"] = "hassan"
        c["approved_on"] = today
        print(f"  approved  {sid}  ({c['name']})")
        done += 1
    for sid in ids(reject):
        c = queue.get(sid)
        if not c:
            print(f"  not in the candidate queue: {sid}")
            continue
        c["status"] = "rejected"
        c["rejected_on"] = today
        print(f"  rejected  {sid}  ({c['name']})")
        done += 1

    if done:
        yield_tracker.save(registry, reg_path)
        left = len(candidates(registry))
        print(f"\n{done} decided, {left} still queued")
    return 0
