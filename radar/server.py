"""
Local server behind the console's Run page (B1).

Why this exists
---------------
A static HTML file cannot execute Python, so a Run button in `console.html` has
nothing to call. That constraint is the reason B1 was skipped in the first build,
and skipping it was wrong: the answer is a small local server, not a missing
feature.

    python3 run.py --serve        ->  http://127.0.0.1:8765

What it does
------------
    GET  /                    the console, with the Run page live
    GET  /api/state           markets, regions, industries, recent runs
    POST /api/plan            the exact sources and queries a selection would use
    POST /api/run             start a run; returns a job id
    GET  /api/job/<id>        poll status and streamed output
    GET  /reports/<file>      serve a produced report so links work

Design decisions
----------------
**Stdlib only.** `http.server`, no Flask. One less thing to install, one less
thing for IT to approve, and it runs anywhere Python does.

**Runs are subprocesses of run.py, not in-process calls.** The Run page therefore
exercises exactly the same code path as the command line - same flags, same
validation, same output - instead of a parallel implementation that could drift
from it. A crash takes the job down, not the server.

**Bound to 127.0.0.1.** Loopback only, never a network interface. This starts a
process with the API key in its environment on request; that must not be reachable
from the LAN. It also refuses to start if it cannot bind loopback specifically.

**One run at a time.** A second concurrent run would write the same report files
and corrupt the ledger mid-write. The API returns 409 while a job is live.
"""
import datetime, json, os, pathlib, queue, re, subprocess, sys, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]

CONFIGS = {"CA": "config.yaml", "US": "config-us.yaml",
           "REGION": "config-region.yaml"}

MARKET_LABEL = {"CA": "Canada", "US": "United States", "NC": "North Carolina only"}

REGION_LABEL = {
    "ON": "Ontario", "QC": "Quebec", "BC": "British Columbia", "AB": "Alberta",
    "MB": "Manitoba", "SK": "Saskatchewan", "ATL": "Atlantic Canada",
    "CA": "Canada (national)", "US": "United States (national)",
    "NC": "North Carolina", "SC": "South Carolina", "VA": "Virginia",
    "GA": "Georgia", "TX": "Texas", "IN": "Indiana", "PA": "Pennsylvania",
    "OH": "Ohio", "TN": "Tennessee", "KY": "Kentucky", "MI": "Michigan",
    "WI": "Wisconsin", "MN": "Minnesota",
}


# --------------------------------------------------------------------- job model

class Job:
    """One run, executing in a subprocess, with its output streamed to the page."""

    _lock = threading.Lock()
    _current = None
    _jobs = {}

    def __init__(self, argv, summary):
        self.id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + str(id(self))[-4:]
        self.argv = argv
        self.summary = summary
        self.lines = []
        self.status = "running"
        self.started = datetime.datetime.now().isoformat(timespec="seconds")
        self.finished = None
        self.returncode = None
        self.artefacts = []
        Job._jobs[self.id] = self

    @classmethod
    def start(cls, argv, summary):
        with cls._lock:
            if cls._current and cls._current.status == "running":
                return None
            job = cls(argv, summary)
            cls._current = job
        threading.Thread(target=job._run, daemon=True).start()
        return job

    def _run(self):
        self.lines.append(f"$ {' '.join(self.argv)}")
        try:
            proc = subprocess.Popen(
                self.argv, cwd=str(ROOT), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1"})
            for line in proc.stdout:
                self.lines.append(line.rstrip("\n"))
            proc.wait()
            self.returncode = proc.returncode
            self.status = "done" if proc.returncode == 0 else "failed"
        except Exception as e:                                # noqa: BLE001
            self.lines.append(f"server error: {e}")
            self.status = "failed"
            self.returncode = -1
        finally:
            self.finished = datetime.datetime.now().isoformat(timespec="seconds")
            # Pull produced file paths out of the output so the page can link them.
            for ln in self.lines:
                for m in re.finditer(r"(reports/[\w.\-]+)", ln):
                    if m.group(1) not in self.artefacts:
                        self.artefacts.append(m.group(1))

    def payload(self):
        return {"id": self.id, "status": self.status, "summary": self.summary,
                "lines": self.lines, "started": self.started,
                "finished": self.finished, "returncode": self.returncode,
                "artefacts": self.artefacts}


# ------------------------------------------------------------------ state build

def _load_cfg(market):
    name = CONFIGS.get(market)
    if not name or not (ROOT / name).exists():
        return None
    cfg = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
    cfg["_config_path"] = name
    return cfg


def state():
    """Everything the Run page needs to build its form, read off the real configs."""
    from . import search as search_mod

    try:
        registry = search_mod.load(ROOT / "sources/registry.yaml")
    except FileNotFoundError:
        registry = {"sources": [], "industries": {}, "version": None}

    markets = []
    for code, name in CONFIGS.items():
        cfg = _load_cfg(code)
        if cfg is None:
            continue
        boosts = (cfg.get("regions") or {}).get("boosts") or {}
        # Region codes come from the scoring config, not a hand-written list: a
        # code with no boost would score every signal at the market default and
        # silently distort the ranking, so the picker can only offer real ones.
        regions = [{"code": c, "label": REGION_LABEL.get(c, c),
                    "boost": boosts[c],
                    "national": c in ("CA", "US")}
                   for c in sorted(boosts, key=lambda k: (-boosts[k], k))]
        n_sources = sum(
            1 for s in registry["sources"]
            if s.get("status") == "approved"
            and (cfg.get("country") or ("US" if code != "CA" else "CA"))
            in (s.get("countries") or []))
        offline = sorted(p.name for p in (ROOT / "data").glob("signals-*.json")
                         if not p.stem.endswith("-rejected"))
        markets.append({
            "code": code, "label": MARKET_LABEL.get(code, code),
            "config": name, "regions": regions,
            "default_regions": cfg.get("regions_filter") or [],
            "default_industries": cfg.get("industries") or ["wood"],
            "budget": cfg.get("max_searches_per_run"),
            "approved_sources": n_sources,
            "offline_files": [f for f in offline
                              if (code == "CA" and re.fullmatch(r"signals-[\d-]+\.json", f))
                              or (code != "CA" and f.endswith(f"-{code.lower()}.json"))],
        })

    industries = [{"code": k, "label": k.title(),
                   "enabled": bool(v.get("enabled")),
                   "note": v.get("notes") or ""}
                  for k, v in (registry.get("industries") or {}).items()]

    runs = []
    for p in sorted((ROOT / "reports").glob("*-leads.json"), reverse=True)[:12]:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        runs.append({"run_date": d.get("run_date"), "market": d.get("market"),
                     "counts": d.get("counts"), "file": p.name})

    return {
        "markets": markets,
        "industries": industries,
        "registry_version": registry.get("version"),
        "registry_fingerprint": (search_mod.registry_fingerprint(registry)
                                 if registry["sources"] else None),
        "today": datetime.date.today().isoformat(),
        "api_key_present": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "recent_runs": runs,
        "busy": bool(Job._current and Job._current.status == "running"),
        "current_job": Job._current.id if Job._current else None,
    }


# ----------------------------------------------------------------- argv building

def build_argv(sel):
    """
    Turn a Run-page selection into a run.py command line.

    Validated here rather than trusted: this builds an argv for a subprocess, so
    every value is checked against the real configs and anything unrecognised is
    rejected outright instead of passed through.
    """
    market = str(sel.get("market") or "CA").upper()
    if market not in CONFIGS:
        return None, f"unknown market {market!r}"
    cfg = _load_cfg(market)
    if cfg is None:
        return None, f"no config for market {market!r}"

    argv = [sys.executable, "run.py", "--config", CONFIGS[market]]

    regions = [str(r).upper() for r in (sel.get("regions") or []) if str(r).strip()]
    valid = set((cfg.get("regions") or {}).get("boosts") or {})
    bad = [r for r in regions if r not in valid]
    if bad:
        return None, f"unknown region code(s): {', '.join(bad)}"
    if regions:
        argv += ["--regions", ",".join(regions)]

    inds = [str(i).lower() for i in (sel.get("industries") or []) if str(i).strip()]
    if not inds:
        return None, "pick at least one industry"
    if any(not re.fullmatch(r"[a-z]+", i) for i in inds):
        return None, "bad industry name"
    argv += ["--industries", ",".join(inds)]

    as_of = str(sel.get("as_of") or "").strip()
    if as_of:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
            return None, "as_of must be YYYY-MM-DD"
        argv += ["--as-of", as_of]

    offline = str(sel.get("offline") or "").strip()
    if offline:
        # Only a file already in data/, by exact name. Never a path from the page.
        if not re.fullmatch(r"signals-[\w.\-]+\.json", offline):
            return None, "bad offline filename"
        if not (ROOT / "data" / offline).exists():
            return None, f"no such saved signals file: {offline}"
        argv += ["--offline", f"data/{offline}"]
    elif not os.environ.get("ANTHROPIC_API_KEY"):
        return None, ("a live scan needs ANTHROPIC_API_KEY in the environment. "
                      "Either set it and restart the server, or pick a saved "
                      "signals file to re-score instead.")

    if sel.get("dry_run"):
        argv.append("--dry-run")

    bits = [MARKET_LABEL.get(market, market)]
    bits.append(", ".join(REGION_LABEL.get(r, r) for r in regions) if regions
                else "all regions")
    bits.append("+".join(inds))
    bits.append(f"re-score {offline}" if offline else "live scan")
    if sel.get("dry_run"):
        bits.append("dry run, ledger untouched")
    return argv, " · ".join(bits)


def plan(sel):
    """What a selection would query, without running it."""
    from . import search as search_mod
    market = str(sel.get("market") or "CA").upper()
    cfg = _load_cfg(market)
    if cfg is None:
        return {"error": f"unknown market {market!r}"}

    regions = [str(r).upper() for r in (sel.get("regions") or []) if str(r).strip()]
    valid = set((cfg.get("regions") or {}).get("boosts") or {})
    bad = [r for r in regions if r not in valid]
    if bad:
        return {"error": f"unknown region code(s): {', '.join(bad)}"}
    if regions:
        cfg["regions_filter"] = regions
    inds = [str(i).lower() for i in (sel.get("industries") or []) if str(i).strip()]
    if inds:
        cfg["industries"] = inds

    as_of = str(sel.get("as_of") or "").strip() or datetime.date.today().isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
        return {"error": "as_of must be YYYY-MM-DD"}

    registry = search_mod.load(ROOT / "sources/registry.yaml")
    srcs = search_mod.select(registry, cfg, as_of)
    qs = search_mod.expand(srcs, cfg, as_of)
    used = {q["source_id"] for q in qs}
    return {
        "as_of": as_of,
        "market": market,
        "industries": inds or ["wood"],
        "regions": regions,
        "active_tiers": sorted(search_mod.active_tiers(as_of)),
        "iso_week": datetime.date.fromisoformat(as_of).isocalendar()[1],
        "budget": int(cfg.get("max_searches_per_run", 12)),
        "selected": len(srcs),
        "fingerprint": search_mod.registry_fingerprint(registry),
        "queries": [{"n": i, "source": q["source_name"], "access": q["access"],
                     "tier": q["tier"], "query": q["query"]}
                    for i, q in enumerate(qs, 1)],
        "cut": [{"id": s["id"], "access": s.get("access"), "tier": s.get("tier"),
                 "rank": s.get("rank", 50)}
                for s in srcs if s["id"] not in used],
    }


# ---------------------------------------------------------------------- handler

class Handler(BaseHTTPRequestHandler):
    server_version = "SignalRadar"

    def log_message(self, fmt, *a):                           # quieter console
        if "/api/job/" not in (self.path or ""):
            sys.stderr.write("  %s %s\n" % (self.command, self.path))

    # ------------------------------------------------------------------ helpers
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, default=str)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    # ---------------------------------------------------------------------- GET
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path

        if path in ("/", "/index.html"):
            from . import console
            cfg = _load_cfg("CA") or {}
            out = console.build(cfg, out_path=str(ROOT / "reports/console.html"),
                                reports_dir=str(ROOT / "reports"),
                                data_dir=str(ROOT / "data"), served=True)
            return self._send(200, pathlib.Path(out).read_text(encoding="utf-8"),
                              "text/html; charset=utf-8")

        if path == "/api/state":
            return self._send(200, state())

        if path.startswith("/api/job/"):
            job = Job._jobs.get(path.rsplit("/", 1)[-1])
            if job is None:
                return self._send(404, {"error": "no such job"})
            return self._send(200, job.payload())

        if path.startswith("/reports/"):
            name = pathlib.Path(path).name          # strip any traversal
            f = ROOT / "reports" / name
            if not f.exists() or not f.is_file():
                return self._send(404, "not found", "text/plain; charset=utf-8")
            ctype = {".html": "text/html; charset=utf-8",
                     ".md": "text/plain; charset=utf-8",
                     ".csv": "text/csv; charset=utf-8",
                     ".json": "application/json; charset=utf-8",
                     ".docx": "application/vnd.openxmlformats-officedocument"
                              ".wordprocessingml.document"}.get(f.suffix, "application/octet-stream")
            return self._send(200, f.read_bytes(), ctype)

        return self._send(404, {"error": "not found"})

    # --------------------------------------------------------------------- POST
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        sel = self._body()

        if path == "/api/plan":
            try:
                return self._send(200, plan(sel))
            except Exception as e:                            # noqa: BLE001
                return self._send(500, {"error": str(e)})

        if path == "/api/run":
            argv, msg = build_argv(sel)
            if argv is None:
                return self._send(400, {"error": msg})
            job = Job.start(argv, msg)
            if job is None:
                return self._send(409, {"error": "a run is already in progress - "
                                                 "one at a time, so two runs cannot "
                                                 "write the same report files"})
            return self._send(200, job.payload())

        return self._send(404, {"error": "not found"})


def serve(cfg=None, port=8765):
    """Start the console server on loopback."""
    from . import console
    console.build(_load_cfg("CA") or {}, out_path=str(ROOT / "reports/console.html"),
                  reports_dir=str(ROOT / "reports"), data_dir=str(ROOT / "data"),
                  served=True)

    # Loopback only, explicitly. This starts subprocesses carrying the API key in
    # their environment; it must not be reachable from the network.
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        print(f"could not bind 127.0.0.1:{port} - {e}")
        print(f"try another port:  python3 run.py --serve --port {port + 1}")
        return 1

    url = f"http://127.0.0.1:{port}"
    key = "set" if os.environ.get("ANTHROPIC_API_KEY") else "NOT SET"
    print(f"\n  Signal Radar console   {url}")
    print(f"  ANTHROPIC_API_KEY      {key}")
    if key == "NOT SET":
        print("                         live scans are disabled; you can still "
              "re-score saved signals")
    print("  loopback only, one run at a time")
    print("  Ctrl-C to stop\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
    return 0
