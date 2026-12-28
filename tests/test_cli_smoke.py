#!/usr/bin/env python3
"""
Every command-line entry point must at least start and exit cleanly.

Why this exists
---------------
`--show-prompt` crashed with "too many values to unpack (expected 2)" and shipped
that way. `build_prompt()` was changed to return a third value when the search
engine was added, and this one caller was never updated.

132 tests passed throughout, because every one of them imported modules and
called functions directly. Not one of them ran the program the way a user runs
it. The bug was found by an editor's type checker on someone else's machine.

So this suite is deliberately shallow and deliberately broad: it invokes each
flag as a subprocess, exactly as a person would, and checks the exit code. It
will not catch a wrong answer. It catches the whole class of failure where a
code path simply does not execute - which is the class that unit tests missed.

Run:  python3 tests/test_cli_smoke.py
"""
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

PASS, FAIL = [], []


def run(label, args, expect_zero=True, must_contain=None, any_exit=False):
    """any_exit: the command must not crash, but its exit code carries meaning."""
    # stdin closed on purpose. --review-sources prompts for an approval
    # decision, so the suite hung forever the first time the candidate queue
    # was non-empty - a test that passes only while a queue happens to be
    # empty is not a test. With no stdin, any prompt gets EOF and exits.
    r = subprocess.run([sys.executable, "run.py", *args], cwd=str(ROOT),
                       capture_output=True, text=True, timeout=180,
                       stdin=subprocess.DEVNULL)
    crashed = "Traceback (most recent call last)" in (r.stderr + r.stdout)
    if any_exit:
        ok = not crashed
    else:
        ok = (r.returncode == 0) if expect_zero else (r.returncode != 0)
    if crashed:
        ok = False
    detail = ""
    if ok and must_contain and must_contain not in (r.stdout + r.stderr):
        ok, detail = False, f"output missing {must_contain!r}"
    if not ok and not detail:
        tail = (r.stderr or r.stdout).strip().split("\n")[-1][:110]
        detail = f"exit {r.returncode}: {tail}"
    (PASS if ok else FAIL).append(label)
    print(f"  {'ok  ' if ok else 'FAIL'} {label}" + (f"   {detail}" if detail else ""))


def check(label, got, want):
    ok = got == want
    (PASS if ok else FAIL).append(label)
    print(f"  {'ok  ' if ok else 'FAIL'} {label}"
          + ("" if ok else f"   got {got!r}, want {want!r}"))


def discovered_flags():
    """
    Every no-argument flag the parser advertises, read from --help.

    Hard-coding the list is what let this suite miss things twice. It was built
    after `--show-prompt` shipped broken; then `--fetch-preview` was added, not
    added here, and shipped broken too - referencing `cfg` before it existed.
    Both were caught by a user, not by the tests.

    So the list is derived rather than written. A new flag is covered the moment
    it exists, and anything deliberately excluded has to be named below with a
    reason, which makes the gap visible instead of accidental.
    """
    r = subprocess.run([sys.executable, "run.py", "--help"], cwd=str(ROOT),
                       capture_output=True, text=True, timeout=60)
    flags = set(re.findall(r"(--[a-z][a-z-]+)(?=[\s,\]])", r.stdout))
    # Flags that take a value, or that would act on the outside world.
    needs_value = {"--offline", "--config", "--since", "--as-of", "--port",
                   "--regions", "--industries", "--label", "--approve",
                   "--reject", "--ingest-feedback"}
    excluded = {
        "--help": "trivial, tested separately",
        "--serve": "blocks forever; it is a server",
        "--discover": "makes live API calls and costs money",
        "--now": "only meaningful with --discover",
        "--validate-outcomes": "makes live API calls and costs money",
        "--fetch-preview": "makes outbound HTTP requests to real sites",
        "--dry-run": "modifier, exercised in the offline cases",
        "--no-history": "modifier, exercised in the offline cases",
    }
    return sorted(flags - needs_value - set(excluded)), excluded


def test_every_flag_starts():
    """Run each discovered no-argument flag and require a clean exit."""
    flags, excluded = discovered_flags()
    print(f"\nEvery no-argument flag the parser advertises ({len(flags)} found)\n")
    # Some diagnostics report "not configured" through the exit code, which is
    # the point of them. Non-zero there is correct, not a failure.
    reports_status = {"--check"}
    for f in flags:
        run(f"{f} starts cleanly", [f], any_exit=f in reports_status)
    print(f"\n  excluded on purpose ({len(excluded)}):")
    for f, why in sorted(excluded.items()):
        print(f"      {f:<22} {why}")
    # --fetch-preview cannot be run here, but its wiring can be: it must appear
    # AFTER cfg is built, which is the exact bug that shipped.
    src = (ROOT / "run.py").read_text(encoding="utf-8")
    cfg_at = src.index("cfg = yaml.safe_load(")
    fp_at = src.index("if args.fetch_preview:")
    check("--fetch-preview is wired after cfg exists", fp_at > cfg_at, True)


def main():
    test_every_flag_starts()
    print("\nNamed cases\n")

    # --- read-only commands: no API key, no writes --------------------------
    run("--help", ["--help"], must_contain="usage")
    run("--plan", ["--plan"], must_contain="run date")
    run("--plan --as-of", ["--plan", "--as-of", "2026-10-19"], must_contain="run date")
    run("--sources", ["--sources"], must_contain="sources")
    run("--show-prompt", ["--show-prompt"], must_contain="ROLE")
    run("--feedback-metrics", ["--feedback-metrics"])
    run("--review-sources (empty queue)", ["--review-sources"])

    # --- the scoring pipeline, offline --------------------------------------
    data = sorted(p.name for p in (ROOT / "data").glob("signals-*.json")
                  if "rejected" not in p.name)
    if data:
        first = data[0]
        run(f"--offline {first}", ["--offline", f"data/{first}"], must_contain="report:")
        run("--offline --dry-run", ["--offline", f"data/{first}", "--dry-run"])
        run("--offline --no-history", ["--offline", f"data/{first}", "--no-history"])
        run("--offline --regions", ["--offline", f"data/{first}", "--regions", "ON,QC"])
        run("--offline --industries", ["--offline", f"data/{first}", "--industries", "wood"])
        run("--offline --as-of", ["--offline", f"data/{first}", "--as-of", "2026-10-19"])

    run("--console", ["--console"], must_contain="console:")

    # --- second market, if configured ---------------------------------------
    if (ROOT / "config-us.yaml").exists():
        run("--config config-us.yaml --plan", ["--config", "config-us.yaml", "--plan"])

    # --- bad input must fail cleanly, not traceback -------------------------
    run("rejects an unknown region", ["--offline", f"data/{data[0]}", "--regions", "ZZ"],
        expect_zero=False)
    run("rejects a missing offline file", ["--offline", "data/does-not-exist.json"],
        expect_zero=False)

    print(f"\n{'-' * 62}\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("failed: " + ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
