#!/usr/bin/env python3
"""
The fetch stage: dates, feeds, and the relevance filter.

Why this exists
---------------
`access: fetch` was declared on 18 of 22 Canadian sources and implemented on
none of them. When it finally was, the first live run exposed three separate
failures in one go:

  A  eight sources returned 403 or 503  - the default urllib User-Agent
  B  one returned 404                   - a URL written by hand, never opened
  C  one returned 15 items, all noise   - a whole provincial newsroom, unfiltered

A and B are one-line fixes. C is the one that matters, because it did not look
like a failure: the fetch "succeeded", and the cost was paid in tokens spent
asking a model whether a road closure in Duncan is a buying signal.

Every noise case below is a real headline from that run. Every signal case is a
real headline the system should have surfaced and did not. If the filter is ever
loosened or tightened, these decide whether it got better or worse.

Run:  python3 tests/test_fetcher.py
"""
import datetime
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from radar.fetcher import (BROAD_CATEGORIES, _parse_date as parse_date,
                           discover_feed, extract_items,
                           is_relevant, parse_feed)

PASS, FAIL = [], []
TODAY = datetime.date(2026, 10, 22)


def check(label, got, want):
    ok = got == want
    (PASS if ok else FAIL).append(label)
    print(f"  {'ok  ' if ok else 'FAIL'} {label}"
          + ("" if ok else f"   got {got!r}, want {want!r}"))


# --------------------------------------------------------------------- dates
def test_dates():
    print("\nDate formats seen in real feeds and listings\n")
    cases = [
        ("Tue, 14 Oct 2026 09:00:00 GMT", "2026-10-14", "RFC-822"),
        ("2026-10-14T09:00:00Z", "2026-10-14", "ISO with Z"),
        ("2026-10-14T09:00:00-04:00", "2026-10-14", "ISO with offset"),
        ("2026-10-14", "2026-10-14", "plain ISO"),
        ("Oct 7, 2026", "2026-10-07", "abbreviated month"),
        ("November 16, 2023", "2023-11-16", "full month"),
        ("no date here at all", None, "absent"),
    ]
    for text, want, label in cases:
        check(f"{label}: {text[:30]}", parse_date(text), want)

    # The ISO pattern once used \b before the day, which does not match between
    # "14" and "T" - every timestamped Atom entry silently lost its date and was
    # dropped as undateable.
    check("timestamped entry is not dropped",
          parse_date("2026-10-14T09:00:00Z") is not None, True)


# ----------------------------------------------------------------- relevance
def test_relevance_against_real_noise():
    print("\nThe BC newsroom's actual output, 2026-10-22 (15 items, 0 relevant)\n")
    noise = [
        "BC Coroners Service releases July, August drug-toxicity death findings",
        "Allenby Road in Duncan closure extended till spring 2027",
        "Beginning immunizations for viral respiratory season",
        "RSV vaccines available to seniors in B.C.",
        "Chilliwack Indigenous Court moving closer to community it serves",
        "Statement on National Seniors Day",
        "New supportive housing opens in Prince George",
    ]
    for n in noise:
        check(f"drops: {n[:52]}", is_relevant(n), False)


def test_relevance_keeps_what_matters():
    print("\nHeadlines the system should never drop\n")
    signal = [
        "an upholstery maker, a contract furniture maker Land Federal Support for Manufacturing Automation",
        "Component producer completes the country's first robotic roof truss line",
        "Larkmoor & Sons expands Rivertown wood manufacturing facility",
        "Northfield Cabinets receives $1 million federal investment",
        "Province invests in forestry sector modernization",
        "Nunavut's first modular housing manufacturing facility opens in Arviat",
        "Ottawa commits $430M to expand skilled trades apprenticeship training",
        "CITT advances cabinet and vanity safeguard inquiry to October hearings",
    ]
    for s in signal:
        check(f"keeps: {s[:52]}", is_relevant(s), True)


def test_relevance_is_deliberately_generous():
    print("\nThe filter errs towards keeping - a false negative loses the week\n")
    # These are borderline. Keeping them costs one line in a list the model then
    # reads; dropping them could lose a real lead. Keeping is the right error.
    check("bare 'manufacturing' is kept",
          is_relevant("New manufacturing support announced for the region"), True)
    check("bare 'jobs' is kept",
          is_relevant("500 jobs coming to Windsor"), True)
    check("a source's own extra keywords are honoured",
          is_relevant("Nouvelle usine d'ebenisterie a Granby", ("ebenisterie",)), True)
    check("case is ignored", is_relevant("CABINET MAKER EXPANDS"), True)
    check("empty title is not relevant", is_relevant(""), False)
    # A known, accepted false positive. "SkyTrain expansion" is kept because
    # "expansion" is kept, and "expansion" has to be kept - it is the single
    # most common word in a real facility announcement. Narrowing the term to
    # exclude transit would start a list of exceptions that grows forever and
    # eventually swallows something real. One stray line per run is cheaper.
    check("accepted false positive: transit 'expansion' survives",
          is_relevant("SkyTrain expansion reaches tunnelling milestone"), True)
    check("None title does not crash", is_relevant(None), False)


def test_only_broad_sources_are_filtered():
    print("\nTrade press is on-topic by definition and must not be filtered\n")
    check("provincial newsroom is filtered",
          "state_funding" in BROAD_CATEGORIES, True)
    check("federal newsroom is filtered",
          "federal_funding" in BROAD_CATEGORIES, True)
    check("trade press is NOT filtered",
          "industry_press" in BROAD_CATEGORIES, False)
    check("auctions are NOT filtered",
          "auctions_and_used_equipment" in BROAD_CATEGORIES, False)
    check("associations are NOT filtered",
          "associations_and_events" in BROAD_CATEGORIES, False)


# ---------------------------------------------------------------- feed logic
ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>BC Gov News</title>
  <entry>
    <title>Province invests in forestry sector modernization</title>
    <link href="https://news.gov.bc.ca/releases/2026FOR0101-001"/>
    <updated>2026-10-14T09:00:00Z</updated>
  </entry>
  <entry>
    <title>RSV vaccines available to seniors in B.C.</title>
    <link href="https://news.gov.bc.ca/releases/2026HLTH0099-002"/>
    <updated>2026-10-15T12:00:00Z</updated>
  </entry>
  <entry>
    <title>Something from two years ago</title>
    <link href="https://news.gov.bc.ca/releases/2024OLD0001"/>
    <updated>2024-03-01T12:00:00Z</updated>
  </entry>
</feed>"""

RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
  <title>Wood Industry</title>
  <item>
    <title>Component producer completes robotic roof truss line</title>
    <link>https://tradejournal.example/atlas-robotic-truss/</link>
    <pubDate>Tue, 14 Oct 2026 09:00:00 GMT</pubDate>
  </item>
</channel></rss>"""


def test_parse_feed():
    print("\nFeeds parse, and the date window is enforced\n")
    atom = parse_feed(ATOM, within_days=45, today=TODAY)
    check("Atom: recent entries only", len(atom), 2)
    check("Atom: 2024 entry dropped",
          all("two years ago" not in i["title"] for i in atom), True)
    check("Atom: title read", atom[0]["title"].startswith("RSV")
          or atom[0]["title"].startswith("Province"), True)
    check("Atom: href attribute read, not element text",
          atom[0]["url"].startswith("https://news.gov.bc.ca/releases/"), True)

    rss = parse_feed(RSS, within_days=45, today=TODAY)
    check("RSS: one item", len(rss), 1)
    check("RSS: link element read", rss[0]["url"],
          "https://tradejournal.example/atlas-robotic-truss/")
    check("RSS: RFC-822 pubDate", rss[0]["date"], "2026-10-14")

    check("garbage in does not crash",
          parse_feed("<html>not a feed</html>", today=TODAY), [])
    check("empty string does not crash", parse_feed("", today=TODAY), [])


def test_discover_feed():
    print("\nFeed discovery - read the URL off the page instead of guessing it\n")
    # Guessing is exactly how the registry acquired a 404.
    page = ('<html><head><title>News</title>'
            '<link rel="alternate" type="application/rss+xml" '
            'title="Releases" href="/releases.rss"></head><body></body></html>')
    check("relative href is resolved against the page",
          discover_feed(page, "https://news.gov.bc.ca/ministries/jobs"),
          "https://news.gov.bc.ca/releases.rss")

    atom_link = ('<head><link type="application/atom+xml" rel="alternate" '
                 'href="https://x.ca/feed.atom"></head>')
    check("Atom type is recognised too",
          discover_feed(atom_link, "https://x.ca/news"),
          "https://x.ca/feed.atom")

    entities = ('<head><link rel="alternate" type="application/rss+xml" '
                'href="/f?a=1&amp;b=2"></head>')
    check("HTML entities in the href are decoded",
          discover_feed(entities, "https://x.ca/news"), "https://x.ca/f?a=1&b=2")

    check("a page with no feed returns None",
          discover_feed("<html><head></head></html>", "https://x.ca"), None)
    check("a stylesheet link is not a feed",
          discover_feed('<link rel="stylesheet" href="/a.css">', "https://x.ca"),
          None)


# ------------------------------------------------------------------ HTML path
def test_extract_items():
    print("\nHTML listing extraction, for sources with no feed\n")
    page = """
    <ul class="news">
      <li><a href="/releases/2026/cabinet-maker-expands">Cabinet maker expands
          Surrey plant</a> <time>2026-10-14</time></li>
      <li><a href="/releases/2022/old-award">An award from 2022</a>
          <time>2022-06-01</time></li>
    </ul>"""
    got = extract_items(page, "https://news.gov.bc.ca/", within_days=45, today=TODAY)
    titles = [i["title"] for i in got]
    check("recent item extracted",
          any("Cabinet maker expands" in t for t in titles), True)
    check("2022 item outside the window is dropped",
          any("2022" in t for t in titles), False)
    check("relative link made absolute",
          all(i["url"].startswith("http") for i in got), True)
    check("empty page returns nothing",
          extract_items("", "https://x.ca", today=TODAY), [])


# ------------------------------------------------------- recovery and retry
def test_retry_only_on_transient_failures():
    print("\nRetry policy - a 403 means the same thing twice\n")
    from radar import fetcher as F
    for err, want in [("TimeoutError: read timed out", True),
                      ("HTTP 503", True), ("HTTP 502", True), ("HTTP 429", True),
                      ("HTTP 403", False), ("HTTP 404", False),
                      ("HTTP 401", False)]:
        got = any(k in err for k in F.RETRYABLE)
        check(f"{err:<30} retried={want}", got, want)


def _stub(pages):
    """Replace fetch() with a dictionary lookup, recording every call."""
    from radar import fetcher as F
    calls = []

    def fake(url, timeout=None, attempts=2):
        calls.append(url)
        return pages.get(url, (None, "HTTP 404"))
    F.fetch = fake
    return calls


def test_blocked_page_recovers_through_its_feed():
    print("\nA 403 on the news index is not a 403 on the feed\n")
    from radar import fetcher as F
    original = F.fetch
    try:
        calls = _stub({
            "https://press.example": (None, "HTTP 403"),
            "https://press.example/feed/": (RSS, None),
        })
        src = [{"id": "p", "name": "Trade Press", "url": "https://press.example",
                "access": "fetch", "category": "industry_press"}]
        items, rep = F.harvest(src, within_days=45, today=TODAY, verbose=False)
        check("the blocked source still produced an item", len(items), 1)
        check("reported as recovered, not failed", rep[0]["ok"], True)
        check("the route is recorded", "feed probe" in rep[0]["via"], True)
        check("the feed path was tried", "https://press.example/feed/" in calls, True)
    finally:
        F.fetch = original


def test_javascript_listing_is_named_as_such():
    print("\nA page that fetches and parses to nothing is diagnosed, not hidden\n")
    from radar import fetcher as F
    original = F.fetch
    try:
        _stub({"https://js.example": ("<html><head></head><body>"
                                      "<div id=app></div></body></html>", None)})
        src = [{"id": "j", "name": "JS newsroom", "url": "https://js.example",
                "access": "fetch", "category": "state_funding"}]
        items, rep = F.harvest(src, within_days=45, today=TODAY, verbose=False)
        check("no items", len(items), 0)
        check("recorded as fetched, not blocked", rep[0]["ok"], True)
        check("raw count is zero, so the cause is readable", rep[0]["raw"], 0)
        check("nothing was dropped by the filter", rep[0]["dropped"], 0)
    finally:
        F.fetch = original


def test_dropped_titles_are_reported():
    print("\nThe filter has to show its work\n")
    from radar import fetcher as F
    original = F.fetch
    try:
        page = ("<html><head></head><body>"
                '<li><a href="/1">Province invests in forestry modernization</a>'
                "<time>2026-10-14</time></li>"
                '<li><a href="/2">Seasonal vaccines now available to seniors</a>'
                "<time>2026-10-15</time></li>"
                '<li><a href="/3">Highway 7 closure extended</a>'
                "<time>2026-10-16</time></li></body></html>")
        _stub({"https://gov.example": (page, None)})
        src = [{"id": "g", "name": "Provincial newsroom", "url": "https://gov.example",
                "access": "fetch", "category": "state_funding"}]
        items, rep = F.harvest(src, within_days=45, today=TODAY, verbose=False)
        r = rep[0]
        check("three items found before filtering", r["raw"], 3)
        check("one kept", r["items"], 1)
        check("two dropped", r["dropped"], 2)
        # Without this, "0 relevant (10 dropped)" is unreadable: a filter that
        # works and a filter eating the week's best lead print the same line.
        check("the dropped titles are recorded for review",
              len(r["dropped_titles"]), 2)
        check("the kept one is the real signal",
              items[0]["title"].startswith("Province invests"), True)
    finally:
        F.fetch = original


def test_trade_press_is_never_filtered():
    print("\nAn off-topic-looking headline in the trade press is still kept\n")
    from radar import fetcher as F
    original = F.fetch
    try:
        page = ("<html><head></head><body>"
                '<li><a href="/1">Obituary: a founder remembered</a>'
                "<time>2026-10-14</time></li></body></html>")
        _stub({"https://trade.example": (page, None)})
        src = [{"id": "t", "name": "Trade Press", "url": "https://trade.example",
                "access": "fetch", "category": "industry_press"}]
        items, rep = F.harvest(src, within_days=45, today=TODAY, verbose=False)
        check("kept despite matching no market term", len(items), 1)
        check("nothing dropped", rep[0]["dropped"], 0)
    finally:
        F.fetch = original


def main():
    test_dates()
    test_relevance_against_real_noise()
    test_relevance_keeps_what_matters()
    test_relevance_is_deliberately_generous()
    test_only_broad_sources_are_filtered()
    test_parse_feed()
    test_discover_feed()
    test_extract_items()
    test_retry_only_on_transient_failures()
    test_blocked_page_recovers_through_its_feed()
    test_javascript_listing_is_named_as_such()
    test_dropped_titles_are_reported()
    test_trade_press_is_never_filtered()
    print(f"\n{'-' * 62}\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("failed: " + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
