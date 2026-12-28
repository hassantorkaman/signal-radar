"""
Persistent company ledger and novelty classification.

The problem this solves
-----------------------
Until now every run was an isolated snapshot. A company that had already been
reported four times appeared in the new week's list looking exactly like a fresh
find, and the only thing distinguishing it was the words "CARRIED FORWARD" typed
by hand into its summary. That is inconsistent, unverifiable, and it pads the
main list with names sales has already seen - which is the complaint behind
"we are working on some of these already."

The 2026-09-23 Canadian run is the reference case. Fourteen signals, nine
companies. Four of those companies carried the *identical source URL* they had
carried on 2026-09-14: Northfield Panel (its fifth consecutive appearance, same June
24 groundbreaking every time), Hollowbrook Cabinets, Fairmont Fine Interiors and
Northfield Cabinets. Nothing about any of them had changed.

What this module does
---------------------
Keeps a ledger at data/history.json and classifies every company in a run:

    NEW      never appeared in any previous run        -> main list
    UPDATED  appeared before, carries a signal not     -> main list, flagged,
             seen before                                  new signal called out
    OPEN     appeared before, nothing new              -> bottom section

Signal identity
---------------
Two rules, in order, both recorded so a classification can be audited:

  url      the source URL matches a URL already on file           - exact
  restated same signal_type and region, event dates within
           `same_event_days` (default 14)                         - fuzzy

The fuzzy rule exists because of Vantage Hardware. On Sept 14 the radar
found its $15M Rivertown expansion via tradepress.example, event date
Sept 3. On Sept 23 it found the same project via tradejournal.example, event date
Sept 16. Different URL, different date, one project. URL matching alone would
have called that new news and pushed it back into the main list. It is a newer
article about a known project, which is not the same thing, and the report says
so in those words.

Idempotence
-----------
Re-scoring an existing run - which is what happens when a config change is
tested against saved signals - must not inflate appearance counts or turn a
week's own findings into repeats of themselves. Recording a run date already on
file replaces that entry rather than adding to it.
"""
import datetime, json, pathlib, re

LEDGER_DEFAULT = "data/history.json"
SAME_EVENT_DAYS = 14

CLASS_NEW, CLASS_UPDATED, CLASS_OPEN = "NEW", "UPDATED", "OPEN"


# --------------------------------------------------------------------- helpers

SUFFIXES = (r"\b(inc|ltd|ltee|ltée|llc|l\.l\.c|corp|corporation|co|company|"
            r"limited|incorporated|group|groupe|holdings|enterprises)\b\.?")


def _norm(name):
    """
    Company key. Strips the bracketed location, legal suffixes, punctuation and
    case, so "Northfield Cabinets / Northfield Millwork Ltd. (Rivertown, SK)" and
    "Northfield Cabinets (Rivertown)" resolve to one ledger entry.

    Guard on over-stripping: "co" is a legal suffix in "Oakbend Lumber Company" but
    it is the entire distinguishing word in "A Co" or "Smith & Co", where removing
    it leaves a one-letter key that would collide with anything else starting the
    same way. So if stripping leaves less than three characters, keep the
    unstripped form. Found by the feedback test, where "A Co" normalised to "a"
    and the ledger lookup silently missed.
    """
    s = str(name or "").lower()
    s = re.sub(r"\([^)]*\)", " ", s)                    # drop "(London, ON)"
    s = s.split("/")[0]                                  # first trading name
    bare = re.sub(r"[^a-z0-9 ]", " ", s)
    bare = re.sub(r"\s+", " ", bare).strip()

    # "& Co" / "and Co" is a trading-name construction, not a legal suffix: in
    # "Smith & Co" the Co IS the name. Protect it before suffix stripping, using a
    # letter sentinel - a punctuation one still leaves a word boundary, so the
    # \bco\b in SUFFIXES matched straight through it.
    s = re.sub(r"(?:&|\band)\s*co\b\.?", " xcosentinel", s)
    stripped = re.sub(SUFFIXES, " ", s)
    stripped = stripped.replace("xcosentinel", "co")
    stripped = re.sub(r"[^a-z0-9 ]", " ", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip()

    return stripped if len(stripped) >= 3 else bare


def _keys(name):
    """
    EVERY key a company name could normalise to, best first.

    _norm() picks one key: it drops the bracket and keeps the part before the
    slash. That is right until the same company arrives with its names in the
    other order.

        "Northfield Cabinets / Northfield Millwork Ltd. (Rivertown, SK)"
            -> northfield cabinets
        "Northfield Millwork Ltd. (Northfield Cabinets)"
            -> northfield millwork

    One company, two ledger entries. The status line went from "reported 3
    times, first 2026-09-14" to "reported 2 times, first 2026-10-22" - the
    count went DOWN and the first-seen date moved LATER, which an append-only
    ledger cannot do. It had silently started a second file on the same shop.

    That is the one number this module exists to produce. A company reported
    five times with no outreach is the argument; reporting it as twice is not.

    So: generate a key for the whole name, for each slash-separated trading
    name, and for the contents of any bracket that is not just a location.
    Lookup tries them all; writes still use the primary key, so existing
    ledgers keep working untouched.
    """
    raw = str(name or "")
    out, seen = [], set()

    def add(candidate):
        k = _norm(candidate)
        if k and k not in seen:
            seen.add(k)
            out.append(k)

    add(raw)                                   # primary: what _norm does today
    for part in raw.split("/"):                # "A / B" -> both trading names
        add(part)
    for inner in re.findall(r"\(([^)]*)\)", raw):
        # A bracket holds either a location ("Rivertown, SK") or the other
        # trading name ("Northfield Cabinets"). A location is the common case and
        # must never become a key, or every company in one town would collide.
        if not _looks_like_a_place(inner):
            add(inner)
    return out


def _looks_like_a_place(text):
    """
    Is this bracket a location rather than another trading name?

    Two rules, both deliberately blunt, because a false "name" is far worse
    than a false "place": turning "Rivertown" into a key would merge every
    company in Rivertown into one ledger entry.

      "Rivertown, SK" / "Fairfield, CA" / "London, ON"  - last part is a 2-letter
                                                      province or state code
      "Rivertown" / "Montreal"                      - a single bare word

    So a bracket only becomes an alias when it has two or more words and no
    trailing two-letter code: "Northfield Cabinets", "doing business as Acme".
    """
    bits = [b.strip().lower() for b in str(text or "").split(",") if b.strip()]
    if not bits:
        return True
    if len(bits) >= 2 and len(bits[-1]) == 2 and bits[-1].isalpha():
        return True
    return len(bits) == 1 and len(bits[0].split()) == 1


def _find(book, name):
    """The ledger record for a company under any of its names, or None."""
    for k in _keys(name):
        rec = book["companies"].get(k)
        if rec is not None:
            return k, rec
    return None, None


def _date(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except (ValueError, TypeError):
        return None


def _url_key(url):
    """Normalise a URL so a trailing slash or query string is not a new source."""
    u = str(url or "").strip().lower()
    u = re.sub(r"^https?://(www\.)?", "", u)
    u = u.split("?")[0].split("#")[0].rstrip("/")
    return u


def signal_key(sig):
    """Stable identity for a signal when its URL is usable."""
    uk = _url_key(sig.get("url"))
    if uk:
        return f"url:{uk}"
    return ("cmp:{}|{}|{}".format(_norm(sig.get("company")),
                                  sig.get("signal_type", "?"),
                                  str(sig.get("date", "?"))[:10]))


# ---------------------------------------------------------------------- ledger

def load(path=LEDGER_DEFAULT):
    p = pathlib.Path(path)
    if not p.exists():
        return {"version": 1, "markets": {}}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"version": 1, "markets": {}}
    d.setdefault("markets", {})
    return d


def save(ledger, path=LEDGER_DEFAULT):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ledger, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def _market_book(ledger, market):
    key = (market or "CA").upper()
    return ledger["markets"].setdefault(key, {"companies": {}})


# -------------------------------------------------------------- classification

def _match_known(sig, known, same_event_days):
    """
    Look for this signal among a company's known signals.

    Returns (key, rule) when found - rule is "url" for an exact source match or
    "restated" for the same event reported later by another outlet - or
    (None, None) when the signal is genuinely new.

    `known` must already exclude anything the current run itself contributed;
    see _prior_signals.
    """
    uk = _url_key(sig.get("url"))
    if uk and f"url:{uk}" in known:
        return f"url:{uk}", "url"

    stype = sig.get("signal_type")
    region = sig.get("region")
    d = _date(sig.get("date"))
    if not (stype and d):
        return None, None

    for k, rec in known.items():
        if rec.get("signal_type") != stype:
            continue
        if rec.get("region") and region and rec["region"] != region:
            continue
        kd = _date(rec.get("date"))
        if kd and abs((d - kd).days) <= same_event_days:
            return k, "restated"
    return None, None


def _prior_signals(rec, run_date):
    """
    A company's known signals EXCLUDING those this run date already contributed.

    Without this, re-scoring a run that is already in the ledger compares the
    run against itself and classifies every company as OPEN - the run's own
    findings read as repeats of themselves. Re-scoring saved signals is how every
    config change gets tested, so this path is exercised constantly and has to be
    genuinely idempotent.
    """
    return {k: v for k, v in (rec.get("signals") or {}).items()
            if v.get("first_seen_run") != run_date}


def classify(leads, cfg=None, ledger=None, market=None, run_date=None,
             ledger_path=None, record=True):
    """
    Annotate each lead with its novelty class, then optionally record the run.

    Mutates each lead in place, adding:
        novelty         NEW | UPDATED | OPEN
        first_seen      date of its first ever appearance   (UPDATED/OPEN)
        times_seen      count of runs it has appeared in, including this one
        weeks_open      whole weeks since first_seen         (UPDATED/OPEN)
        prev_tier       tier at its previous appearance      (UPDATED/OPEN)
        new_signals     list of signals not seen before      (UPDATED)
        restated        list of {company-level} restatement notes
        no_outreach     True when nothing has ever been logged against it

    Returns (fresh, open_items) - fresh keeps the config's ranking order.
    """
    cfg = cfg or {}
    conf = cfg.get("history") or {}
    if conf.get("enabled") is False:
        for l in leads:
            l["novelty"] = CLASS_NEW
        return leads, []

    same_event_days = int(conf.get("same_event_days", SAME_EVENT_DAYS))
    path = ledger_path or conf.get("ledger", LEDGER_DEFAULT)
    ledger = ledger if ledger is not None else load(path)
    book = _market_book(ledger, market or cfg.get("market") or "CA")
    companies = book["companies"]
    run_date = run_date or datetime.date.today().isoformat()

    for lead in leads:
        # Any known name, not just the primary key - see _keys(). A company
        # whose trading names arrive in the other order is the same company.
        key, rec = _find({"companies": companies}, lead["company"])
        if rec is None:
            key = _norm(lead["company"])

        known = _prior_signals(rec, run_date) if rec else {}
        prior_runs = [r for r in (rec or {}).get("appearances", []) if r != run_date]

        if rec is None or not prior_runs:
            # never seen before, or the only run on file IS this one (a re-score)
            lead["novelty"] = CLASS_NEW
            lead["times_seen"] = 1
            lead["first_seen"] = (rec or {}).get("first_seen", run_date)
        else:
            new_sigs, restated = [], []
            for s in lead["signals"]:
                mk, rule = _match_known(s, known, same_event_days)
                if mk is None:
                    new_sigs.append(s)
                elif rule == "restated" and _url_key(s.get("url")) \
                        and f"url:{_url_key(s.get('url'))}" not in known:
                    restated.append({
                        "signal_type": s.get("signal_type"),
                        "first_reported": known[mk].get("date"),
                        "now_reported": s.get("date"),
                        "url": s.get("url"),
                    })

            lead["novelty"] = CLASS_UPDATED if new_sigs else CLASS_OPEN
            lead["new_signals"] = new_sigs
            lead["restated"] = restated
            lead["first_seen"] = rec.get("first_seen", run_date)
            lead["times_seen"] = len(prior_runs) + 1
            prior_tiers = [t for t in (rec.get("tiers") or []) if t.get("run") != run_date]
            prev = prior_tiers[-1] if prior_tiers else {}
            lead["prev_tier"] = prev.get("tier")
            lead["prev_run"] = prev.get("run")
            # A tier recorded from signals that carried no company_type was scored
            # with the 0.70 "unknown" multiplier, so comparing it against a tier
            # scored with real company types manufactures a movement that never
            # happened. Canadian files before 2026-09-23 are all in this state.
            lead["tier_comparable"] = bool(prev) and prev.get("fit_known", True)

            ages = [(_date(run_date) - _date(s.get("date"))).days
                    for s in lead["signals"]
                    if _date(s.get("date")) and _date(run_date)]
            if ages:
                lead["signal_age_days"] = max(ages)
            lead["no_outreach"] = not rec.get("outreach")

            fs = _date(lead["first_seen"])
            rd = _date(run_date)
            if fs and rd:
                lead["weeks_open"] = max(0, (rd - fs).days // 7)

    if record:
        _record(companies, leads, run_date)
        save(ledger, path)

    fresh = [l for l in leads if l["novelty"] in (CLASS_NEW, CLASS_UPDATED)]
    open_items = [l for l in leads if l["novelty"] == CLASS_OPEN]
    return fresh, open_items


def _record(companies, leads, run_date):
    """Write this run into the ledger. Re-recording a known run date replaces it."""
    for lead in leads:
        # Write into the entry this company already has, whatever name it was
        # first filed under. Falling back to _norm() for a genuinely new
        # company keeps existing ledgers byte-identical.
        key, _existing = _find({"companies": companies}, lead["company"])
        if key is None:
            key = _norm(lead["company"])
        rec = companies.setdefault(key, {
            "display_name": lead["company"],
            "first_seen": run_date,
            "appearances": [],
            "signals": {},
            "tiers": [],
            "outreach": [],
        })
        rec["display_name"] = lead["company"]
        if lead.get("company_type"):
            rec["company_type"] = lead["company_type"]

        if run_date not in rec["appearances"]:
            rec["appearances"].append(run_date)
            rec["appearances"].sort()
        rec["last_seen"] = max(rec["appearances"])

        for s in lead["signals"]:
            k = signal_key(s)
            rec["signals"].setdefault(k, {
                "signal_type": s.get("signal_type"),
                "region": s.get("region"),
                "date": s.get("date"),
                "url": s.get("url"),
                "first_seen_run": run_date,
            })

        rec["tiers"] = [t for t in rec["tiers"] if t.get("run") != run_date]
        rec["tiers"].append({
            "run": run_date,
            "tier": lead["tier"],
            "score": lead["score"],
            "display_score": lead.get("display_score"),
            "novelty": lead["novelty"],
            # False when any signal lacked company_type, so this score used the
            # 0.70 "unknown" multiplier and is not comparable to a later one
            "fit_known": all(s.get("company_type") for s in lead["signals"]),
        })
        rec["tiers"].sort(key=lambda t: t["run"])


# ------------------------------------------------------------------ reporting

TIER_RANK = {"MONITOR": 0, "WATCH": 1, "HOT": 2}


def tier_drift(lead):
    """
    'WATCH -> MONITOR (decayed)' when the tier genuinely moved, else ''.

    Returns '' when the previous tier is not comparable - see tier_comparable in
    classify(). Reporting a movement that is really a scoring-model change would
    be inventing a finding, and this report is read by people deciding whether to
    trust it.
    """
    prev = lead.get("prev_tier")
    if not prev or prev == lead.get("tier"):
        return ""
    if not lead.get("tier_comparable", True):
        return ""
    now = lead.get("tier")
    direction = ("decayed" if TIER_RANK.get(now, 0) < TIER_RANK.get(prev, 0) else "rose")
    return f"{prev} -> {now} ({direction})"


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def open_line(lead):
    """One-line summary of an OPEN item, for the bottom section."""
    bits = [f"reported {_plural(lead['times_seen'], 'time')}"]
    if lead.get("first_seen"):
        bits.append(f"first {lead['first_seen']}")
    if lead.get("signal_age_days") is not None:
        bits.append(f"signal {_plural(lead['signal_age_days'], 'day')} old")
    drift = tier_drift(lead)
    bits.append(drift if drift else lead["tier"])
    if lead.get("no_outreach"):
        bits.append("no outreach recorded")
    return ", ".join(bits)


def log_outreach(company, run_date=None, note="", market="CA",
                 ledger_path=LEDGER_DEFAULT):
    """
    Record that someone actually contacted a company.

    Nothing calls this yet - it is the hook the sales questionnaire writes into,
    so "no outreach recorded" stops being an assumption and becomes a fact.
    """
    ledger = load(ledger_path)
    book = _market_book(ledger, market)
    _k, rec = _find(book, company)
    if rec is None:
        return False
    entry = {"date": run_date or datetime.date.today().isoformat(), "note": note}
    log = rec.setdefault("outreach", [])
    # Idempotent: re-ingesting the same reply must not inflate the count. The
    # report reads len(outreach) to decide whether to say "no outreach recorded",
    # so a duplicate here would silently change what the report claims.
    if entry not in log:
        log.append(entry)
    save(ledger, ledger_path)
    return True


def summary(leads):
    """Counts for the console and the report header."""
    out = {CLASS_NEW: 0, CLASS_UPDATED: 0, CLASS_OPEN: 0}
    for l in leads:
        out[l.get("novelty", CLASS_NEW)] = out.get(l.get("novelty", CLASS_NEW), 0) + 1
    return out
