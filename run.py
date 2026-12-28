#!/usr/bin/env python3
"""Signal Radar - weekly buying-signal scan for woodworking manufacturers.

Usage:
  python run.py                                          # live Canada scan
  python run.py --config config-us.yaml                  # live US scan
  python run.py --offline data/sample_signals.json       # demo on saved signals
  python run.py --config config-us.yaml --offline data/sample_us_signals.json
  python run.py --config config-us.yaml --show-prompt    # print the research prompt, no API call

Both live modes need ANTHROPIC_API_KEY.
"""
import argparse, datetime, json, pathlib, re, sys, yaml

__build__ = "2026-12-27"   # bump when shipping a new copy
from radar.score import score
from radar.report import render, split_screened


def _load_dotenv(path=".env"):
    """
    Read a .env file into the environment, if one exists.

    Without this, a .env file only worked through VS Code's `envFile` setting on
    two launch configurations. Running `python run.py --serve` from a terminal -
    the documented way to start the console - would report the key as missing
    even with .env sitting right there, which is a confusing dead end for anyone
    setting this up for the first time.

    Deliberately tiny and dependency-free: KEY=value lines, # comments ignored,
    surrounding quotes stripped. A variable already set in the real environment
    always wins, so an explicit `set ANTHROPIC_API_KEY=...` overrides the file.
    """
    import os
    f = pathlib.Path(path)
    if not f.exists():
        return 0
    loaded = 0
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val
            loaded += 1
    return loaded


def _date_from_filename(path):
    """
    Pull the run date out of a signals filename.

    Re-scoring saved signals is how every config change gets tested, and a
    re-score dated today rather than dated to the data it came from produces a
    report that looks like a fresh week and repeats every company in it. That is
    exactly what happened on 2026-09-28: the Sept 23 signal file was re-scored to
    verify the company-fit multiplier, written out as a Sept 28 report, and read
    as a new weekly list in which all fourteen items were repeats of themselves.
    """
    m = re.search(r"(\d{4}-\d{2}-\d{2})", str(path or ""))
    return m.group(1) if m else None


def main():
    _load_dotenv()          # before anything reads ANTHROPIC_API_KEY
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", help="path to a saved signals JSON (skip live collection)")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--show-prompt", action="store_true",
                    help="print the research prompt this config would send, then exit")
    ap.add_argument("--validate-outcomes", action="store_true",
                    help="look back at past leads and check what actually happened")
    ap.add_argument("--since", type=int, default=None,
                    help="lookback window in days for --validate-outcomes (default 90)")
    ap.add_argument("--as-of", default=None,
                    help="date this run as YYYY-MM-DD. Defaults to the date in the "
                         "--offline filename, else today. A re-score should carry the "
                         "date of the data, not the date it was re-scored")
    ap.add_argument("--no-history", action="store_true",
                    help="skip novelty classification and do not touch the ledger")
    ap.add_argument("--dry-run", action="store_true",
                    help="classify and report but do not write the run into the ledger")
    ap.add_argument("--plan", action="store_true",
                    help="show the exact sources and queries this run would use, then exit")
    ap.add_argument("--sources", action="store_true",
                    help="show the source registry with per-source yield, then exit")
    ap.add_argument("--discover", action="store_true",
                    help="look for new sources and add them to the candidate queue")
    ap.add_argument("--now", action="store_true",
                    help="with --discover, run immediately instead of waiting for "
                         "the monthly schedule")
    ap.add_argument("--review-sources", action="store_true",
                    help="review the candidate queue and approve or reject each one")
    ap.add_argument("--approve", default=None,
                    help="approve candidate source ids (comma-separated, or 'all')")
    ap.add_argument("--reject", default=None,
                    help="reject candidate source ids (comma-separated)")
    ap.add_argument("--ingest-feedback", default=None, metavar="CSV",
                    help="read a returned sales feedback CSV and log outreach")
    ap.add_argument("--feedback-metrics", action="store_true",
                    help="show new-lead rate, precision and conversion from feedback")
    ap.add_argument("--fetch-preview", action="store_true",
                    help="fetch the source listings and show what they published "
                         "recently, without calling the model or spending anything")
    ap.add_argument("--version", action="store_true",
                    help="print the build stamp of this copy")
    ap.add_argument("--check", action="store_true",
                    help="diagnose the setup: where it is running, whether .env was "
                         "found, and whether the API key is visible")
    ap.add_argument("--console", action="store_true",
                    help="build the HTML console from the ledger and reports")
    ap.add_argument("--serve", action="store_true",
                    help="serve the console with a working Run button on localhost")
    ap.add_argument("--port", type=int, default=8765,
                    help="port for --serve (default 8765)")
    ap.add_argument("--regions", default=None,
                    help="comma-separated province/state codes to scope this run to, "
                         "e.g. --regions ON,QC. Overrides regions_filter in the config. "
                         "'all' clears any filter")
    ap.add_argument("--industries", default=None,
                    help="comma-separated industries, e.g. --industries wood,glass. "
                         "Overrides the config")
    ap.add_argument("--label", default=None,
                    help="suffix for the report filenames, so a scoped run does not "
                         "overwrite the full market report")
    args = ap.parse_args()

    if args.version:
        print(f"signal-radar build {__build__}")
        return 0

    if args.check:
        import os
        here = pathlib.Path.cwd()
        env = here / ".env"
        key = os.environ.get("ANTHROPIC_API_KEY")
        print(f"\n  build               {__build__}")
        print(f"  working directory   {here}")
        print(f"  run.py found here   {(here / 'run.py').exists()}")
        print(f"  .env file           {'FOUND' if env.exists() else 'NOT FOUND in this folder'}")
        if env.exists():
            lines = [l.strip() for l in env.read_text(encoding='utf-8').splitlines()
                     if l.strip() and not l.strip().startswith('#')]
            print(f"  .env contents       {len(lines)} setting(s): "
                  f"{', '.join(l.split('=')[0] for l in lines) or 'none'}")
        print(f"  API key visible     {'YES - live scans enabled' if key else 'NO'}")
        if key:
            print(f"  key starts with     {key[:12]}...  (length {len(key)})")
        else:
            print("\n  To fix:")
            print("    1. Create a file called  .env  in the folder shown above")
            print("       (the same folder as run.py - not inside .vscode)")
            print("    2. Put one line in it:   ANTHROPIC_API_KEY=sk-ant-...")
            print("    3. Save it, then STOP the server with Ctrl+C and start it again.")
            print("       A running server cannot see a .env created after it started.")
        print()
        return 0 if key else 1

    cfg = yaml.safe_load(open(args.config, encoding="utf-8"))
    cfg["_config_path"] = args.config

    if args.fetch_preview:
        from radar import search as search_mod, fetcher
        registry = search_mod.load(cfg.get("search_registry", "sources/registry.yaml"))
        when = args.as_of or datetime.date.today().isoformat()
        srcs = search_mod.select(registry, cfg, when)
        print(f"\nfetching {sum(1 for s in srcs if s.get('access') == 'fetch')} "
              f"listing pages for {cfg.get('market', 'CA')} ({when})\n")
        items, rep = fetcher.harvest(srcs, within_days=int(cfg.get("fetch_window_days", 45)))
        print(f"\n{len(items)} recent items:\n")
        for it in items:
            print(f"  [{it['date']}] {it['source_name'][:26]:<28} {it['title'][:84]}")
        # Show what the relevance filter threw away. Without this, "0 relevant
        # (10 off-topic dropped)" is unreadable: a filter doing its job and a
        # filter eating the week's best lead print exactly the same line. The
        # filter is the component most likely to fail silently, so it is the
        # one that has to show its work.
        dropped_any = [r for r in rep if r.get("dropped")]
        if dropped_any:
            print("\ndropped as off-topic - check these; a real signal here is a bug:")
            for r in dropped_any:
                print(f"\n  {r['name']}")
                for title in r.get("dropped_titles", [])[:12]:
                    print(f"      - {title[:96]}")
                extra = r["dropped"] - 12
                if extra > 0:
                    print(f"      ... and {extra} more")

        empty = [r for r in rep if r["ok"] and not r.get("raw")]
        if empty:
            print(f"\n{len(empty)} source(s) fetched but contained no dated items.")
            print("    The listing is built by JavaScript and the site publishes no")
            print("    feed, so there is nothing in the HTML to parse. Either find a")
            print("    feed URL and add `feed:` to the registry entry, or set")
            print("    `access: search` and stop paying for the request:")
            for r in empty:
                print(f"      {r['name'][:38]:<40} {r['id']}")

        blocked = [r for r in rep if not r["ok"]]
        if blocked:
            print(f"\n{len(blocked)} source(s) could not be fetched "
                  f"(they still reach the model through search):")
            for r in blocked:
                print(f"    {r['name'][:38]:<40} {r['detail']}")
        print()
        return 0


    # --------------------------------------------------- selection overrides
    # These are what make the console's Run page mean anything: the region and
    # industry pickers map straight onto these two flags, so the UI drives the
    # same code path as the command line rather than a parallel one.
    if args.regions is not None:
        want = [r.strip().upper() for r in args.regions.split(",") if r.strip()]
        if want and want != ["ALL"]:
            cfg["regions_filter"] = want
            # Scoring boosts are keyed by region; a code with no boost would score
            # every signal at the market default and silently distort the ranking.
            known = set((cfg.get("regions") or {}).get("boosts") or {})
            unknown = [r for r in want if r not in known]
            if unknown:
                print(f"error: unknown region code(s) for this market: {', '.join(unknown)}")
                print(f"       valid: {', '.join(sorted(known))}")
                return 2
        else:
            cfg.pop("regions_filter", None)

    if args.industries is not None:
        want = [i.strip().lower() for i in args.industries.split(",") if i.strip()]
        if want:
            cfg["industries"] = want

    market = cfg.get("market")

    # A scoped run must not overwrite the full market report. Label it, either
    # from --label or automatically from the region selection.
    label = args.label
    if label is None and cfg.get("regions_filter"):
        label = "-".join(r.lower() for r in cfg["regions_filter"])
        # config-nc.yaml is already the North Carolina market AND filters to NC, so
        # the auto-label repeated the market slug: 2026-09-23-nc-nc-signal-report.
        # A label that adds nothing is just noise in the filename.
        if market and label == market.lower():
            label = None
    if label:
        cfg["_label"] = label

    if args.serve:
        from radar import server
        return server.serve(cfg, port=args.port)

    # ------------------------------------------------- source-database commands
    if args.plan or args.sources:
        from radar import search as search_mod
        registry = search_mod.load(cfg.get("search_registry", "sources/registry.yaml"))
        if args.sources:
            from radar import yield_tracker
            print(yield_tracker.render_report(registry))
        else:
            when = args.as_of or datetime.date.today().isoformat()
            print(search_mod.describe(registry, cfg, when))
        return 0

    if args.discover or args.review_sources or args.approve or args.reject:
        from radar import discover
        if args.approve or args.reject:
            return discover.decide(cfg, approve=args.approve, reject=args.reject)
        if args.review_sources:
            return discover.review(cfg)
        return discover.run(cfg, force=args.now, as_of=args.as_of)

    # ------------------------------------------------------- feedback loop (B5)
    if args.ingest_feedback:
        from radar import feedback
        res = feedback.ingest(args.ingest_feedback, market=market or "CA")
        print(f"feedback: {res['answered']} answered of {res['rows']} rows "
              f"({res['blank']} left blank), {res['outreach_logged']} outreach "
              f"entries written to the ledger")
        print(f"          stored in {res['store']}\n")
        print(feedback.render_metrics(feedback.metrics()))
        return 0

    if args.feedback_metrics:
        from radar import feedback
        print(feedback.render_metrics(feedback.metrics(market=market)))
        return 0

    # --------------------------------------------------------- HTML console (B2-B4)
    if args.console:
        from radar import console
        path = console.build(cfg)
        print(f"console: {path}")
        return 0

    if args.validate_outcomes:
        from radar.outcomes import validate_outcomes
        _, metrics = validate_outcomes(cfg, since_days=args.since, offline=args.offline)
        if metrics:
            print(f"\n  reviewed              {metrics['companies_reviewed']}")
            print(f"  confirmed purchase    {metrics['confirmed_purchase']}")
            print(f"  likely purchase       {metrics['likely_purchase']}")
            print(f"  RFQ issued            {metrics['rfq_issued']}")
            print(f"  project active        {metrics['project_active']}")
            print(f"  stalled               {metrics['stalled']}")
            print(f"  no public evidence    {metrics['no_public_evidence']}")
            print(f"\n  AT LEAST {metrics['acted_floor_pct']}% demonstrably acted "
                  f"({metrics['demonstrably_acted']}/{metrics['companies_reviewed']})")
            if metrics["won_by"]:
                print(f"  won by: {metrics['won_by']}")
            print(f"\n  {metrics['caveat']}")
        return 0

    if args.show_prompt:
        from radar.collect import build_prompt
        # build_prompt returns (prompt, registry, plan). The third value was
        # added with the search engine and this caller was not updated, so
        # --show-prompt crashed with 'too many values to unpack'. Caught by the
        # editor's type checker, not by the tests - none of them ran the CLI
        # flags, which is why test_cli_smoke now does.
        prompt, registry, _plan = build_prompt(cfg)
        if registry:
            from radar.sources import allowed_domains
            doms = sorted(allowed_domains(registry))
            print(f"# registry: {registry['_path']}  ({len(doms)} approved domains)\n")
        print(prompt)
        return 0

    if args.offline:
        # A clean message, not a traceback. A stack trace for "you typed the
        # wrong filename" is the kind of thing that sends someone hunting for a
        # bug in the code when the fix is one character in their command.
        _p = pathlib.Path(args.offline)
        if not _p.exists():
            print(f"error: no such signals file: {args.offline}")
            here = sorted(x.name for x in pathlib.Path("data").glob("signals-*.json")
                          if "rejected" not in x.name)
            if here:
                print("\n  available in data/:")
                for n in here:
                    print(f"    data/{n}")
            return 2
        try:
            signals = json.load(open(args.offline, encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"error: {args.offline} is not valid JSON - {e}")
            return 2
        print(f"offline mode: {len(signals)} signals from {args.offline}")
        if cfg.get("source_registry"):
            from radar.sources import load_registry, filter_signals
            reg = load_registry(cfg["source_registry"])
            signals, rejected = filter_signals(signals, reg, cfg)
            if rejected:
                print(f"validation: {len(rejected)} rejected")
                for r in rejected:
                    print(f"    - {str(r.get('company'))[:45]:<45} {r['_rejected']}")
    else:
        from radar.collect import collect
        signals = collect(cfg)

    run_date = args.as_of or _date_from_filename(args.offline) \
        or datetime.date.today().isoformat()
    if args.offline and not args.as_of and run_date != datetime.date.today().isoformat():
        print(f"dating this run {run_date} (from the signals filename), not today - "
              f"pass --as-of to override")

    # A region-scoped run must produce a region-scoped report. The filter already
    # narrows source selection and names the regions in every query, which handles
    # a live scan - but re-scoring a saved file collected market-wide would keep
    # every region in it. Asking for "Canada, Ontario and Quebec" and getting BC
    # and Saskatchewan companies back is not a defensible answer, so signals
    # outside the selection are dropped here too.
    #
    # National items are kept: a federal tax measure or funding programme applies
    # to Ontario and Quebec as much as anywhere, and those are exactly the market
    # levers the report is meant to surface.
    if cfg.get("regions_filter"):
        want = set(cfg["regions_filter"])
        national = {"CA", "US"}
        before = len(signals)
        signals = [s for s in signals
                   if s.get("region") in want or s.get("region") in national]
        dropped = before - len(signals)
        if dropped:
            print(f"region filter: {len(signals)} of {before} signals in "
                  f"{', '.join(sorted(want))} (plus national items); "
                  f"{dropped} outside the selection dropped")

    leads = score(signals, cfg, today=datetime.date.fromisoformat(run_date))

    # -------------------------------------------------- novelty classification
    open_items = []
    if args.no_history:
        for l in leads:
            l["novelty"] = "NEW"
        fresh = leads
    else:
        from radar.history import classify, summary
        fresh, open_items = classify(leads, cfg=cfg, market=market,
                                     run_date=run_date, record=not args.dry_run)
        counts = summary(leads)
        print(f"history: {counts['NEW']} new, {counts['UPDATED']} updated, "
              f"{counts['OPEN']} previously reported with nothing new"
              + ("  [dry run - ledger not written]" if args.dry_run else ""))

    render(fresh, out_dir="reports", today=run_date, market=market, cfg=cfg,
           open_items=open_items)

    # Feedback table, emitted every run so sending it is the default rather than
    # something to remember. Levers are excluded - nobody can contact a tax measure.
    from radar import feedback
    # Screened rows are excluded here too. Asking a salesperson "did you contact
    # a pulp mill?" about a pulp mill wastes the one question we get to ask
    # them each week, and teaches them the form is not worth filling in.
    from radar.report import (split_levers as _sl, split_context as _sc,
                              split_screened as _ss)
    _, _rest = _sl(fresh, cfg)
    _, _rest = _sc(_rest, cfg)
    _, _companies = _ss(_rest, cfg)
    fb_rows = feedback.rows_for(_companies, open_items)
    if fb_rows:
        fb_md, fb_csv = feedback.write(fb_rows, run_date, market or "CA",
                                      label=cfg.get("_label"))
        print(f"feedback: {fb_md} and {fb_csv}  ({len(fb_rows)} companies to ask about)")

    # console listing must match the report - levers are reported separately,
    # so don't print them among the ranked companies
    from radar.report import split_levers, split_context
    # Same three-way split, in the same order, as report.render(). This summary
    # is the thing most people actually read - it is printed in the terminal and
    # in the console's Run log - so a row excluded from the report and listed
    # here anyway is the exact failure the split exists to prevent.
    levers, _rest = split_levers(fresh, cfg)
    context, _rest = split_context(_rest, cfg)
    screened, companies = split_screened(_rest, cfg)
    if levers:
        print("\nMarket levers (reported above the ranking):")
        for l in levers:
            print(f"  {l['company']}")

    if context:
        print("\nSector context (not leads - no company to call):")
        for l in context:
            print(f"  {l['company'][:60]:<62}[{l.get('company_type','?')}]")

    print("\nTop leads:" if companies else
          "\nNo new company leads this week - no source produced a named company "
          "with a buying signal.")
    for l in companies[:8]:
        disp = f"{l['display_score']:3d}/100" if "display_score" in l else f"{l['score']:6.1f}"
        tag = " UPDATED" if l.get("novelty") == "UPDATED" else ""
        print(f"  {l['tier']:8s} {disp}  {l['company'][:46]:<46} "
              f"[{l.get('company_type','?')}]{tag}")

    if screened:
        print("\nScreened out - wrong machine family (in the report, with reasons):")
        for l in screened:
            print(f"  {l['company'][:48]:<50}{(l.get('screened_why') or '')[:58]}")

    if open_items:
        print("\nPreviously reported, nothing new (held at the end of the report):")
        from radar.history import open_line
        for l in open_items:
            print(f"  {l['company'][:46]:<46} {open_line(l)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
