"""
Source registry + research-prompt builder.

Loads a market source registry (e.g. sources/us-sources.yaml) and turns it into
a single, consistent research prompt that the collector uses on every run.

Why this exists as its own module:
  - The source allowlist is auditable in one place and editable without code.
  - Every run uses identical extraction instructions, so week-to-week results
    are comparable rather than drifting with prompt wording.
  - The governance position ("we only read these sources") is enforceable,
    because the prompt names the allowlist and the validator checks against it.

Public API:
    registry = load_registry("sources/us-sources.yaml")
    prompt   = build_prompt(registry, cfg, today)
    ok, why  = validate_signal(signal, registry, cfg)
"""

from __future__ import annotations
import datetime
import pathlib
from urllib.parse import urlparse

import yaml

DEFAULT_LOOKBACK_DAYS = 90


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------
def load_registry(path: str | pathlib.Path) -> dict:
    """Load a source registry YAML file."""
    p = pathlib.Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Source registry not found: {p}")
    reg = yaml.safe_load(p.read_text(encoding="utf-8"))
    reg.setdefault("categories", {})
    reg.setdefault("queries", [])
    reg["_path"] = str(p)
    return reg


def allowed_domains(registry: dict) -> set[str]:
    """Every domain named in the registry — used to validate findings."""
    domains: set[str] = set()
    for cat in registry.get("categories", {}).values():
        for src in cat.get("sources", []) or []:
            for key in ("url", "api"):
                if src.get(key):
                    host = urlparse(src[key]).netloc.lower()
                    if host:
                        domains.add(host[4:] if host.startswith("www.") else host)
            for ex in src.get("examples", []) or []:
                host = urlparse(ex).netloc.lower()
                if host:
                    domains.add(host[4:] if host.startswith("www.") else host)
    return domains


def source_lines(registry: dict) -> list[str]:
    """Flatten the registry into readable lines for the prompt."""
    lines: list[str] = []
    for cat_name, cat in registry.get("categories", {}).items():
        prio = cat.get("priority", "medium").upper()
        lines.append(f"\n[{prio}] {cat_name.replace('_', ' ').upper()}")
        if cat.get("why"):
            lines.append(f"  Context: {' '.join(cat['why'].split())}")
        for src in cat.get("sources", []) or []:
            bits = [f"  - {src['name']}"]
            if src.get("url"):
                bits.append(f"({src['url']})")
            lines.append(" ".join(bits))
            if src.get("look_for"):
                lines.append(f"      look for: {' '.join(src['look_for'].split())}")
            if src.get("queries"):
                lines.append(f"      queries: {'; '.join(src['queries'])}")
    return lines


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------
def _schema_block(cfg: dict, registry: dict) -> str:
    types = ", ".join(cfg.get("signal_weights", {}).keys())
    regions = ", ".join(cfg.get("regions", {}).get("boosts", {}).keys())
    fits = ", ".join(cfg.get("company_fit", {}).keys()) or "manufacturer, distributor, unknown"
    return f"""
OUTPUT FORMAT — return ONLY a JSON array, no prose before or after.

Each element:
{{
  "company":      str,   # legal or trading name. If a source describes an unnamed
                         # site, use "<city, ST> facility (via <source>)".
  "signal_type":  str,   # exactly one of: {types}
  "company_type": str,   # exactly one of: {fits}
                         # Judge what the business DOES, not its size. A company
                         # that machines wood is a manufacturer. A company that
                         # sells hardware, components or machinery to manufacturers
                         # is a distributor. An industry body is an association.
  "region":       str,   # two-letter US state code, or "US" if genuinely national
                         # Valid: {regions}
  "date":         str,   # YYYY-MM-DD — the publication or event date, whichever
                         # is earlier and verifiable. Never guess a date to make
                         # something look fresh; if unknown, omit the finding.
  "summary":      str,   # ONE factual sentence. Include dollar amounts, square
                         # footage, job counts, machine brands and program names
                         # exactly as stated in the source.
  "url":          str,   # direct link to the specific page, not a homepage
  "confidence":   str    # "high"   = government record, award database, or filing
                         # "medium" = independent trade-press reporting
                         # "low"    = company self-issued press release only
}}
"""


def build_prompt(registry: dict, cfg: dict, today: str | None = None) -> str:
    """Build the full research prompt used for a collection run."""
    today = today or datetime.date.today().isoformat()
    lookback = int(cfg.get("lookback_days", DEFAULT_LOOKBACK_DAYS))
    market = registry.get("market", cfg.get("market", "US"))
    naics = registry.get("naics_codes", {})
    # Brand lists live under `brands:` in the registry so the vendor is never
    # named in code - only in the config a deployment supplies.
    brands = registry.get("brands") or {}
    own_brands = brands.get("own") or registry.get("own_brands", [])
    competitors = brands.get("competitor") or registry.get("competitor_brands", [])
    queries = cfg.get("queries") or registry.get("queries", [])

    naics_txt = "\n".join(f"  {code} — {desc}" for code, desc in naics.items())

    return f"""Today is {today}.

ROLE
You are a research analyst for a company that sells industrial CNC woodworking
machinery — panel saws, CNC routers, edgebanders, sanders and automated
production cells — to {market} wood-products manufacturers.

Your job is to find PUBLIC evidence that a specific company is likely to be
planning an equipment investment. You are not writing marketing copy and you are
not summarising the industry. You are producing a verifiable list of leads.

TARGET INDUSTRIES (NAICS)
{naics_txt}

APPROVED SOURCES — work only from these
{chr(10).join(source_lines(registry))}

RESEARCH TOPICS — cover each one
{chr(10).join(f"  {i}. {' '.join(q.split())}" for i, q in enumerate(queries, 1))}

MACHINE BRAND INTELLIGENCE
  Our own brands: {', '.join(own_brands)}
    If one of these appears in an auction or used-equipment listing, that is an
    existing install base changing hands — record it as own_install_base.
  Competitor brands: {', '.join(competitors)}
    If one of these appears at auction or in a shop being re-equipped, that is a
    displacement opportunity — note the brand in the summary.

HARD RULES
  1. Every finding must come from a real search result you actually retrieved.
     Never invent a company, a figure, a date or a URL. If you are unsure whether
     something is real, leave it out. A short accurate list beats a long one.
  2. Only findings published or dated within the last {lookback} days.
  3. One row per distinct public event. If a company has two genuinely separate
     events, emit two rows — do not merge them, and do not split one event into
     two rows to inflate a score.
  4. NO PERSONAL INFORMATION. Record company-level facts only. If a source names
     an individual, describe the company action without the person's name
     (write "the company's general manager said", never the name itself).
  5. Prefer government records and award databases over press releases. A company
     announcing its own news is weaker evidence than a funding body confirming it.
     Set "confidence" honestly — most findings are "medium".
  6. Deduplicate across sources. The same award reported by three outlets is one
     finding; cite the most authoritative URL.
  7. Link to the specific article or record, never to a homepage or search page.
  8. If a topic genuinely produced nothing this period, return nothing for it.
     An empty result is a valid and useful answer. Do not pad the list.

{_schema_block(cfg, registry)}
Return the JSON array now."""


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
# Name shapes that are a statistic, a programme or an aggregate rather than a
# business. Checked at collection so a non-company never reaches the report in the
# first place - the 2026-10-02 run put "Canadian furniture manufacturing sales -
# July data" into the ranked list because nothing rejected it on the way in.
#
# Deliberately narrow: it matches phrases that can only describe a report or a
# programme, never a trading name. A real company called "Northfield Millwork" must
# pass. Anything this catches wrongly shows up as a rejection in the run log with
# its reason, so a false positive is visible rather than silent.
NON_COMPANY_PATTERNS = (
    "sales rise", "sales fall", "sales data", " - july data", " - august data",
    "manufacturing sales", "survey results", "survey shows", "index rose",
    "index fell", "statistics", "roles, various", "various locations",
    "cohort", "sector outlook", "market outlook", "price index",
)


def looks_like_a_company(name: str, cfg: dict | None = None) -> tuple[bool, str]:
    """
    Is this a business someone could phone, or a report about an industry?

    Returns (ok, reason). The validation requirement is that a signal has to
    be about a specific company. A sector figure has no owner, no address and
    nobody to call, so it cannot be a lead no matter how it scores.
    """
    n = " " + str(name or "").strip().lower() + " "
    if len(n.strip()) < 2:
        return False, "empty company name"
    extra = tuple((cfg or {}).get("non_company_patterns") or ())
    for pat in NON_COMPANY_PATTERNS + extra:
        if pat in n:
            return False, (f"not a company - the name contains '{pat.strip()}', which "
                           f"describes a statistic or programme, not a business")
    return True, ""


def validate_signal(signal: dict, registry: dict, cfg: dict,
                    today: datetime.date | None = None) -> tuple[bool, str]:
    """
    Check one collected signal against the registry and config.
    Returns (ok, reason). Reason is '' when ok.
    """
    today = today or datetime.date.today()
    required = ("company", "signal_type", "region", "date", "summary", "url")
    for field in required:
        if not signal.get(field):
            return False, f"missing required field '{field}'"

    if signal["signal_type"] not in cfg.get("signal_weights", {}):
        return False, f"unknown signal_type '{signal['signal_type']}'"

    # A lead has to be a company. Context items are still useful, but they belong
    # in the context section, not the ranking - and they must be tagged as such
    # rather than arriving as a fake company with a real-looking score.
    ok, why = looks_like_a_company(signal.get("company"), cfg)
    if not ok and signal.get("company_type") not in ("government", "association"):
        return False, why

    boosts = cfg.get("regions", {}).get("boosts", {})
    if boosts and signal["region"] not in boosts:
        return False, f"unknown region '{signal['region']}'"

    fits = cfg.get("company_fit", {})
    ctype = signal.get("company_type", "unknown")
    if fits and ctype not in fits:
        return False, f"unknown company_type '{ctype}'"

    try:
        d = datetime.date.fromisoformat(str(signal["date"])[:10])
    except ValueError:
        return False, f"unparseable date '{signal['date']}'"
    age = (today - d).days
    if age < 0:
        return False, "date is in the future"
    if age > int(cfg.get("lookback_days", DEFAULT_LOOKBACK_DAYS)):
        return False, f"older than lookback window ({age} days)"

    host = urlparse(signal["url"]).netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    if not host:
        return False, "url has no host"
    if cfg.get("enforce_allowlist", False):
        allowed = allowed_domains(registry)
        if not any(host == a or host.endswith("." + a) for a in allowed):
            return False, f"domain '{host}' not in source allowlist"

    return True, ""


def filter_signals(signals: list[dict], registry: dict, cfg: dict,
                   today: datetime.date | None = None) -> tuple[list[dict], list[dict]]:
    """Split signals into (kept, rejected-with-reason)."""
    kept, rejected = [], []
    for s in signals:
        ok, why = validate_signal(s, registry, cfg, today)
        (kept if ok else rejected).append(s if ok else {**s, "_rejected": why})
    return kept, rejected
