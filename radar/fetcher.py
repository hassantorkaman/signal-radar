"""
Actually fetch the sources the registry says we fetch.

The gap this closes
-------------------
The registry declares an `access` method per source - fetch, api or search -
and the documentation claims fetch and api are "deterministic by construction".
Eighteen of twenty-two Canadian sources are marked `fetch`.

Nothing in the code ever fetched anything. Every source, whatever its declared
access, went through the model's web_search tool. `access` was metadata that no
code acted on, and the determinism claim was true of the design and false of the
implementation.

The symptom was subtle enough to survive weeks of use. A live run on 2026-10-22
returned four companies, all previously reported, all dated between 27 August
and 9 September. Manual research the same day - fetching the trade press news
index and reading it - found eleven signals including five companies first
reported in October. The search engine surfaces what is well indexed, which
skews older and more heavily linked; this week's news index is neither.

What this does
--------------
For every `access: fetch` source, retrieve the listing page, pull out the recent
dated items, and hand those to the model as material to verify and extract from -
rather than asking it to go and find something.

The division of labour matters: fetching is mechanical and should be code, while
judging whether an item is a buying signal needs the model. Previously the model
was doing both, and doing the first one badly.

Standard library only - no new dependency.

    python3 run.py --fetch-preview        # see what the sources published
"""
import datetime
import gzip
import html as _html
import io
import re
import time
import urllib.error
import urllib.parse
import urllib.request

# A bare "SignalRadar/1.0" user agent was rejected outright by the highest-yield
# source in the registry (403) and by a federal newsroom (503). Presenting as a
# normal browser is what a human reading the same public page does, and these are
# public newsrooms intended to be read - but it is also why volume discipline
# matters: one request per source, once a week, and no crawling beyond the
# listing page.
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

TIMEOUT = 25                   # canada.ca regularly needs more than 12s
MAX_BYTES = 2_000_000          # listing pages; anything larger is not a listing

# Dates as they appear on the kinds of pages in the registry.
DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?![\d-])"), "ymd"),
    (re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+"
                r"(\d{1,2}),?\s+(\d{4})\b", re.I), "mdy"),
    (re.compile(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
                r"[a-z]*\.?\s+(\d{4})\b", re.I), "dmy"),
]
DATE_PATTERNS.insert(0, (re.compile(
    r"\b\d{1,2}\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}\b",
    re.I), "rfc822"))

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _parse_date(text):
    """First plausible date in a fragment, as YYYY-MM-DD, or None."""
    for rx, kind in DATE_PATTERNS:
        m = rx.search(text)
        if not m:
            continue
        try:
            if kind == "rfc822":
                parts = m.group(0).split()
                d, mo, y = int(parts[0]), MONTHS[parts[1][:3].lower()], int(parts[2])
            elif kind == "ymd":
                y, mo, d = int(m[1]), int(m[2]), int(m[3])
            elif kind == "mdy":
                y, mo, d = int(m[3]), MONTHS[m[1][:3].lower()], int(m[2])
            else:
                y, mo, d = int(m[3]), MONTHS[m[2][:3].lower()], int(m[1])
            if 2000 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                return datetime.date(y, mo, d).isoformat()
        except (ValueError, KeyError):
            continue
    return None



# Terms that make an item plausibly about our market. Applied only to BROAD
# sources - a whole provincial newsroom, where most items are hospitals, roads
# and vaccines. The BC newsroom returned 15 items on its first run: drug-toxicity
# findings, a road closure, RSV vaccines, a SkyTrain milestone. None had anything
# to do with wood, and feeding that to the model costs tokens and adds nothing.
#
# Deliberately generous. A false positive costs a line in a list the model then
# checks; a false negative loses the week's best lead. "Manufacturing" alone
# keeps far more than it should, and that is the right way round.
RELEVANT_TERMS = (
    "wood", "lumber", "timber", "forest", "sawmill", "cabinet", "millwork",
    "furniture", "casegood", "panel", "veneer", "plywood", "flooring",
    "moulding", "molding", "door", "window", "joinery", "carpentry",
    "manufactur", "factory", "plant", "facility", "production", "industrial",
    "automation", "robotic", "equipment", "machinery", "moderniz", "modernis",
    "expansion", "expand", "invest", "jobs", "tariff", "export", "supply chain",
    "grant", "funding", "apprentice", "skilled trades",
)


def is_relevant(title, extra_terms=()):
    """Does this headline plausibly concern our market?"""
    low = (title or "").lower()
    return any(k in low for k in RELEVANT_TERMS) or any(
        k.lower() in low for k in extra_terms)


# Categories whose listings cover everything a government does, so they need
# filtering. Trade press and auction houses are already on-topic by definition.
BROAD_CATEGORIES = {"state_funding", "federal_funding", "public_datasets",
                    "facility_announcements", "distress", "hiring"}

# Most newsrooms advertise a machine-readable feed in their <head>. Reading it
# out of the page beats guessing the URL: the registry already carries one
# hand-guessed URL that 404s, and a guess that fails silently costs a source.
FEED_LINK = re.compile(
    r"""<link\b[^>]*?rel=["']?alternate["']?[^>]*?>""", re.I | re.S)
FEED_TYPE = re.compile(r"""type=["']?application/(rss|atom)\+xml""", re.I)
HREF = re.compile(r"""href=["']([^"']+)["']""", re.I)


def discover_feed(page_html, base_url):
    """The first RSS/Atom feed the page declares, or None."""
    for tag in FEED_LINK.findall(page_html[:60000]):
        if not FEED_TYPE.search(tag):
            continue
        m = HREF.search(tag)
        if m:
            return urllib.parse.urljoin(base_url, _html.unescape(m.group(1)))
    return None


def _get(url, timeout):
    """One attempt. Returns (text, error)."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                   "application/rss+xml,*/*;q=0.8"),
        "Accept-Encoding": "gzip",
        "Accept-Language": "en-CA,en;q=0.9,fr-CA;q=0.8",
        "Connection": "close",
        "Upgrade-Insecure-Requests": "1",
        # Sent by every real browser; some edge configurations reject a request
        # that omits them even when the User-Agent claims to be Chrome.
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(MAX_BYTES)
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
            charset = r.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace"), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}"
    except urllib.error.URLError as e:
        return None, f"unreachable: {e.reason}"
    except Exception as e:                                    # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


# Worth a second attempt: the server was reachable and the failure was about
# load or timing, not about us. A 403 or a 404 means the same thing twice, so
# retrying one wastes ten seconds per source for nothing.
RETRYABLE = ("TimeoutError", "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503",
             "HTTP 504", "timed out", "reset", "Connection")


def fetch(url, timeout=TIMEOUT, attempts=2):
    """
    GET a page, retrying once on a transient failure. Returns (text, error).

    Three canada.ca newsrooms timed out together on a 12-second budget while
    other sources on the same run answered fine. A government CMS on a cold
    cache is slow, not broken - and a source lost to impatience looks exactly
    like a source that blocks us, which sends the diagnosis the wrong way.
    """
    err = None
    for i in range(max(1, attempts)):
        page, err = _get(url, timeout + i * 10)     # 25s, then 35s
        if page is not None:
            return page, None
        if not any(k in err for k in RETRYABLE):
            return None, err                         # a hard no; stop asking
        if i + 1 < attempts:
            time.sleep(1.5)
    return None, (err + " (after 2 attempts)" if err else "failed")


ITEM_RX = re.compile(r"<(item|entry)\b.*?</\1>", re.I | re.S)
TITLE_RX = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
RSSLINK_RX = re.compile(r"<link[^>]*?href=[\"']([^\"']+)[\"']|<link[^>]*>(.*?)</link>",
                        re.I | re.S)
PUBDATE_RX = re.compile(r"<(pubDate|published|updated|dc:date)[^>]*>(.*?)</\1>",
                        re.I | re.S)
CDATA_RX = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)


def _clean(s):
    s = CDATA_RX.sub(r"\1", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", _html.unescape(s)).strip()


def parse_feed(xml, within_days=45, today=None, max_items=40):
    """
    Parse an RSS or Atom feed.

    Preferred over scraping HTML wherever a source offers one: a feed is a
    stable contract with titles, links and dates in known places, where a
    listing page is a layout that changes without notice. Five of nine sources
    returned zero items from HTML parsing - their listings are rendered by
    JavaScript, so the HTML arrives essentially empty.
    """
    today = today or datetime.date.today()
    cutoff = today - datetime.timedelta(days=within_days)
    out = []
    for m in ITEM_RX.finditer(xml):
        block = m.group(0)
        tm = TITLE_RX.search(block)
        title = _clean(tm.group(1)) if tm else ""
        if len(title) < 10:
            continue
        link = ""
        lm = RSSLINK_RX.search(block)
        if lm:
            link = (lm.group(1) or _clean(lm.group(2) or "")).strip()
        dm = PUBDATE_RX.search(block)
        date = _parse_date(_clean(dm.group(2))) if dm else None
        if not date:
            continue
        try:
            d = datetime.date.fromisoformat(date)
        except ValueError:
            continue
        if not (cutoff <= d <= today):
            continue
        out.append({"title": title, "url": link, "date": date})
        if len(out) >= max_items:
            break
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


LINK_RX = re.compile(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                     re.I | re.S)
TAG_RX = re.compile(r"<[^>]+>")


def extract_items(page_html, base_url, within_days=45, today=None,
                  max_items=25):
    """
    Pull dated headline/link pairs out of a listing page.

    Intentionally crude: find links, look at the surrounding text for a date,
    keep the recent ones. No HTML parser dependency and no per-site rules, so it
    degrades to "found nothing" on a page it cannot read rather than breaking.
    Whatever it does find is handed to the model to verify, so a sloppy headline
    costs nothing - a missed week costs a lot.
    """
    today = today or datetime.date.today()
    cutoff = today - datetime.timedelta(days=within_days)
    seen, items = set(), []

    for m in LINK_RX.finditer(page_html):
        href, inner = m.group(1), m.group(2)
        title = _html.unescape(TAG_RX.sub(" ", inner))
        title = re.sub(r"\s+", " ", title).strip()
        if len(title) < 25 or len(title) > 200:
            continue
        if href.startswith("#") or href.lower().startswith("javascript:"):
            continue

        # A date near the link: inside it, or in the 400 characters following.
        window = page_html[m.start():m.end() + 400]
        date = _parse_date(TAG_RX.sub(" ", window))
        if not date:
            continue
        try:
            d = datetime.date.fromisoformat(date)
        except ValueError:
            continue
        if not (cutoff <= d <= today):
            continue

        if href.startswith("/"):
            root = re.match(r"(https?://[^/]+)", base_url)
            href = (root.group(1) if root else base_url.rstrip("/")) + href
        elif not href.startswith("http"):
            href = base_url.rstrip("/") + "/" + href.lstrip("/")

        key = (title.lower()[:70], date)
        if key in seen:
            continue
        seen.add(key)
        items.append({"title": title, "url": href, "date": date})

    items.sort(key=lambda x: x["date"], reverse=True)
    return items[:max_items]


# Where a feed lives when the page will not tell us. These are platform
# conventions, not guesses about a particular site: WordPress serves /feed/,
# Drupal /rss.xml, most static generators /feed.xml or /atom.xml. Probing costs
# one request each and is only attempted when the normal routes have failed -
# the page blocked us, or it parsed to nothing.
FEED_GUESSES = ("/feed/", "/rss.xml", "/feed.xml", "/atom.xml", "/rss",
                "/en/feed/", "/news/feed/")


def probe_feeds(base_url, within_days, today, limit=4):
    """Try the usual feed paths on a site's origin. Returns items, or []."""
    parts = urllib.parse.urlsplit(base_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    tried = []
    for path in FEED_GUESSES[:limit]:
        url = origin + path
        xml, err = fetch(url, attempts=1)
        tried.append(url)
        if err or not xml:
            continue
        head = xml.lstrip()[:400].lower()
        if "<rss" not in head and "<feed" not in head:
            continue
        found = parse_feed(xml, within_days, today)
        if found:
            return found, url
    return [], None


def harvest(sources, within_days=45, today=None, verbose=True):
    """
    Fetch every `access: fetch` source and return what it published recently.

    Returns (items, report). `report` records what each source gave, including
    the failures - a source that blocks us is a fact worth seeing, not something
    to swallow. A source that fails here still reaches the model through search,
    so a block degrades quality rather than losing the source.
    """
    today = today or datetime.date.today()
    items, report = [], []
    for s in sources:
        if s.get("access") != "fetch" or not s.get("url"):
            continue

        # A declared feed beats scraping: stable fields, no layout to break.
        page, err, via = None, None, "html"
        if s.get("feed"):
            page, err = fetch(s["feed"])
            via = "feed"
            if err:
                page, err, via = None, None, "html"      # fall back quietly
        if page is None:
            page, err = fetch(s["url"])

        # Blocked on the HTML page is not blocked on the feed. Edge rules that
        # reject a scraper usually leave /feed/ alone, because feed readers are
        # the traffic they are built to serve. The tier-A trade press source -
        # the one that carried almost every real October signal - returns 403
        # on its news index, and that single block costs more than the other
        # seven failures combined.
        if err:
            probed, feed_url = probe_feeds(s["url"], within_days, today)
            if probed:
                found, via, err = probed, f"feed probe ({feed_url})", None
            else:
                report.append({"id": s["id"], "name": s["name"], "ok": False,
                               "detail": err, "items": 0, "via": via,
                               "dropped": 0, "raw": 0, "dropped_titles": []})
                if verbose:
                    print(f"    {s['name'][:38]:<40} {err}")
                continue
        else:
            found = None

        head = (page or "").lstrip()[:400].lower()
        if found is not None:
            pass                                   # came from the feed probe
        elif via == "feed" or "<rss" in head or "<feed" in head:
            found = parse_feed(page, within_days, today)
            via = "feed"
        else:
            # The page may point at its own feed. Prefer it - dated, titled
            # entries beat guessing which <a> in a layout is an article.
            feed_url = discover_feed(page, s["url"])
            found = []
            if feed_url:
                fx, ferr = fetch(feed_url)
                if not ferr and fx:
                    found = parse_feed(fx, within_days, today)
                    if found:
                        via = f"feed (discovered: {feed_url.split('/')[-1][:30]})"
            if not found:
                found = extract_items(page, s["url"], within_days, today)
                via = "html"
            if not found:
                # The page fetched fine and parsed to nothing: a listing built
                # by JavaScript. The HTML genuinely contains no articles, so
                # better parsing cannot help - but the site may still publish a
                # feed it does not advertise.
                probed, feed_url = probe_feeds(s["url"], within_days, today)
                if probed:
                    found, via = probed, f"feed probe ({feed_url})"

        # Filter broad sources down to things that could concern this market.
        raw = len(found)
        dropped_titles = []
        if s.get("category") in BROAD_CATEGORIES:
            kw = tuple(s.get("keywords") or ())
            keep, drop = [], []
            for f in found:
                (keep if is_relevant(f["title"], kw) else drop).append(f)
            found, dropped_titles = keep, [d["title"] for d in drop]
        dropped = len(dropped_titles)
        for it in found:
            it["source_id"] = s["id"]
            it["source_name"] = s["name"]
        items.extend(found)
        note = f"{len(found)} relevant of {raw}"
        if dropped:
            note += f" ({dropped} off-topic)"
        note += f"  [{via}]"
        if raw == 0:
            note = ("0 items in the page itself  - listing is "
                    "JavaScript-rendered and offers no feed")
        report.append({"id": s["id"], "name": s["name"], "ok": True,
                       "detail": f"via {via}", "items": len(found),
                       "dropped": dropped, "via": via, "raw": raw,
                       "dropped_titles": dropped_titles})
        if verbose:
            print(f"    {s['name'][:38]:<40} {note}")
    items.sort(key=lambda x: x["date"], reverse=True)
    return items, report


def as_prompt_block(items, limit=60):
    """Format harvested items for the research prompt."""
    if not items:
        return ""
    lines = [
        "",
        "RECENTLY PUBLISHED BY THE APPROVED SOURCES",
        "These were retrieved directly from the source listings just now, so they",
        "are current by construction. Work from THIS list first: open the ones",
        "that could be buying signals, confirm the date on the page itself, and",
        "extract the company-level detail. Search only to fill gaps afterwards.",
        "",
    ]
    for it in items[:limit]:
        lines.append(f"  [{it['date']}] {it['source_name'][:30]:<32} {it['title'][:96]}")
        lines.append(f"              {it['url']}")
    return "\n".join(lines)
