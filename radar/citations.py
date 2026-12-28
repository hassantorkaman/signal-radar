"""
Does the cited page actually mention the company? (M23)

The problem
-----------
A collected row named one company and linked to a different company's article.
The Invest Ontario newsroom carried two Ontario wood-fibre investments on the
same index; the model took one item's headline and the other item's URL and
date, and the pipeline accepted it without complaint. The row reached the top
of a report as a WATCH lead.

Nothing anywhere checked the most basic property a citation can have: that the
page says the name.

Why this is worse than a wrong date
-----------------------------------
A wrong date wastes one phone call. A wrong citation is the first thing a
salesperson sees when they click through, and it is unrecoverable - once a list
has sent someone to the wrong company's press release, nothing else on that
list gets the benefit of the doubt.

Why it is not in validate_signal()
----------------------------------
This does network I/O. validate_signal() runs in unit tests with no network and
must stay fast and deterministic. This is a separate pass, run after filtering
and before scoring, and it is skipped entirely in offline mode.

Failure is not rejection
------------------------
Plenty of sources answer 403 to anything that is not a browser. A page we
cannot read is reported `unverified`, kept, and left for a human. Only a page
we DID read, that does not contain the name, is a mismatch.
"""
import re

# Words that identify nothing. "Cabinets Inc" appears on half the industry's
# websites; matching on it would verify everything and catch nothing.
STOPWORDS = {
    "the", "and", "of", "for", "group", "holdings", "company", "companies",
    "inc", "inc.", "llc", "ltd", "ltd.", "limited", "corp", "corp.", "co",
    "co.", "ulc", "lp", "plc", "gmbh", "sa", "nv", "bv", "pty", "enterprises",
    "industries", "international", "manufacturing", "manufacturers", "products",
    "solutions", "systems", "services", "cabinet", "cabinets", "furniture",
    "millwork", "wood", "woods", "timber", "lumber", "forest", "forestry",
    "canada", "canadian", "usa", "america", "american", "national", "regional",
    "north", "south", "east", "west", "new", "sons", "son", "brothers", "bros",
}

MIN_TOKEN_LEN = 4


def distinctive_tokens(company):
    """
    The parts of a company name worth searching a page for.

    "Larkmoor & Sons Ltd. (Rivertown, BC)" -> ["larkmoor", "rivertown"]
    "a finger-joint plant Co Ltd"                 -> ["fraser", "fiber"]
    """
    name = str(company or "")
    # Keep the location in brackets - a town name is highly distinctive.
    name = name.replace("(", " ").replace(")", " ").replace("/", " ")
    name = re.sub(r"[^A-Za-z0-9&\- ]", " ", name)
    out, seen = [], set()
    for raw in name.split():
        t = raw.strip("-&").lower()
        if len(t) < MIN_TOKEN_LEN or t in STOPWORDS or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


def page_mentions(company, page_text):
    """Did any distinctive token from the name appear on the page?"""
    toks = distinctive_tokens(company)
    if not toks:
        return None, []          # nothing checkable in the name
    low = (page_text or "").lower()
    hits = [t for t in toks if t in low]
    return bool(hits), hits


def check(signals, fetch=None, verbose=True, limit=40):
    """
    Verify each signal's URL mentions its company.

    Returns (kept, rejected). Every kept signal carries `citation`:
        verified    the page names the company
        unverified  the page could not be read (403, timeout, no text)
        unnamed     the company name had no distinctive token to search for
    """
    if fetch is None:
        from .fetcher import fetch as _f
        fetch = _f

    kept, rejected, seen = [], [], {}
    for s in signals[:limit]:
        url = s.get("url") or ""
        company = s.get("company") or ""

        if url not in seen:
            seen[url] = fetch(url)
        page, err = seen[url]

        if err or not page:
            s["citation"] = "unverified"
            s["citation_note"] = f"could not read the page ({err or 'empty'})"
            kept.append(s)
            if verbose:
                print(f"    ?  {company[:38]:<40} unverified ({err or 'empty'})")
            continue

        ok, hits = page_mentions(company, page)
        if ok is None:
            s["citation"] = "unnamed"
            s["citation_note"] = "company name has no distinctive token"
            kept.append(s)
            continue
        if ok:
            s["citation"] = "verified"
            s["citation_note"] = f"page mentions: {', '.join(hits[:3])}"
            kept.append(s)
            if verbose:
                print(f"    ok {company[:38]:<40} verified")
        else:
            s["citation"] = "mismatch"
            toks = distinctive_tokens(company)
            s["citation_note"] = (
                f"the cited page does not mention {company!r} - "
                f"searched for {', '.join(toks) if toks else '-'}")
            rejected.append(s)
            if verbose:
                print(f"    X  {company[:38]:<40} MISMATCH - page does not name it")

    # Anything beyond the limit passes through unchecked rather than silently
    # vanishing; the limit is there to cap requests, not to drop findings.
    for s in signals[limit:]:
        s["citation"] = "unverified"
        s["citation_note"] = "beyond the per-run citation check limit"
        kept.append(s)

    return kept, rejected
