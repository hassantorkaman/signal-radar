"""Audit tracked release files without publishing the private name inventory.

Supply the inventory as SIGNAL_RADAR_FORBIDDEN_NAMES (a multiline value), or
locally in the ignored .private/forbidden-names.txt file. The name audit fails
closed if the inventory is missing, invalid, or incomplete. Only report
redacted locations; never print the names or matching text.
"""
import hashlib
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_NAMES_FILE = ROOT / ".private" / "forbidden-names.txt"
NAMES_ENV = "SIGNAL_RADAR_FORBIDDEN_NAMES"
MIN_NAME_PATTERNS = 62
FIXTURES = {
    "data/signals-2026-09-28.json": "dc9c0cb42d3856f523d57e0d10fd82f4be9aaa044e67dd2e06fc14f505d8765d",
    "data/signals-2026-10-05.json": "d6cce5566b2627095c7648e300e059ab50c0e136caa45a8047ea1d37a8f98fc2",
}
SECRETS = [
    re.compile(r"sk-ant-[\w-]{20,}"),
    re.compile(r"gh[pousr]_[\w]{20,}"),
    re.compile(r"AKIA[A-Z0-9]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
PRIVATE_SUFFIXES = {".pem", ".key", ".pfx", ".zip", ".pptx", ".xlsx", ".db", ".sqlite"}
PROHIBITED_INVENTORY = ".github/forbidden-names.txt"


def load_forbidden():
    """Return a pattern and count; no plaintext terms in errors or output."""
    raw = os.environ.get(NAMES_ENV)
    if raw is None and os.environ.get("GITHUB_ACTIONS") != "true":
        # In Actions, never accept a file from the checkout as the inventory:
        # a tracked substitute would defeat the purpose of a private secret.
        try:
            raw = PRIVATE_NAMES_FILE.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raw = None
    if raw is None:
        raise ValueError(
            f"Missing private name inventory: set {NAMES_ENV}, or use the "
            "ignored local .private/forbidden-names.txt file."
        )
    terms = []
    seen = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Match literal names, allowing flexible whitespace in multiword names.
        # Reject malformed records instead of silently weakening the audit.
        if any(ord(c) < 32 and c != "\t" for c in line):
            raise ValueError("Private name inventory has an invalid record.")
        term = " ".join(line.split())
        if not 2 <= len(term) <= 128 or not any(c.isalnum() for c in term):
            raise ValueError("Private name inventory has an invalid record.")
        normalized = term.casefold()
        if normalized in seen:
            raise ValueError("Private name inventory contains duplicate records.")
        seen.add(normalized)
        terms.append(term)
    if len(terms) < MIN_NAME_PATTERNS:
        raise ValueError(
            f"Private name inventory incomplete: at least {MIN_NAME_PATTERNS} distinct records required."
        )
    alternatives = [
        r"\s+".join(re.escape(word) for word in term.split())
        for term in sorted(terms, key=len, reverse=True)
    ]
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(alternatives) + r")(?!\w)", re.IGNORECASE)
    return pattern, len(terms)


def git(*args):
    """Read the index without inheriting potentially identifying git diagnostics."""
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.PIPE)
    except (subprocess.CalledProcessError, OSError):
        raise ValueError("Unable to read Git index safely.")


def indexed_files():
    """Enumerate tracked paths and exact staged blobs; reject merge conflicts."""
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        metadata, raw_name = entry.split(b"\t", 1)
        mode, oid, stage = metadata.decode("ascii").split()
        name = raw_name.decode("utf-8", errors="surrogateescape")
        if stage != "0":
            raise ValueError("Git index contains an unresolved merge conflict.")
        yield name, mode, oid


def redact_location(name, forbidden):
    """Escape controls and remove all identifying names or credentials from paths."""
    # When the inventory is unavailable, names cannot be safely logged.
    if forbidden is None:
        return "[tracked path hidden: missing inventory]"
    safe = forbidden.sub("[redacted]", name)
    for pattern in SECRETS:
        safe = pattern.sub("[redacted]", safe)
    return repr(safe)


def audit_file(content, location, source, fixture, forbidden, errors):
    if fixture and hashlib.sha256(content).hexdigest() != fixture:
        errors.append(f"Illustrative fixture changed: {location} ({source})")
    decoded = content.decode("utf-8", errors="ignore")
    if any(pattern.search(decoded) for pattern in SECRETS):
        errors.append(f"Potential credential: {location} ({source})")
    # SVG and other UTF-8 text assets are covered too. Binary data is decoded
    # best-effort; the audit does not claim to OCR embedded image text.
    if forbidden:
        first = forbidden.search(decoded)
        if first:
            line = decoded.count("\n", 0, first.start()) + 1
            errors.append(f"Identifying name in {location}:{line} ({source})")


def main():
    errors = []
    forbidden = None
    pattern_count = 0
    try:
        forbidden, pattern_count = load_forbidden()
    except (ValueError, re.error) as exc:
        # ValueError messages are controlled above. Regex errors could include
        # pattern fragments, so avoid emitting their original message.
        errors.append(
            str(exc) if not isinstance(exc, re.error)
            else "Private name inventory could not be compiled."
        )
    try:
        entries = list(indexed_files())
    except (ValueError, UnicodeError):
        errors.append("Unable to enumerate tracked Git files safely.")
        entries = []
    paths = {name for name, _, _ in entries}
    errors.extend(f"Missing illustrative fixture: {name}" for name in FIXTURES if name not in paths)

    for name, mode, oid in entries:
        location = redact_location(name, forbidden)
        if forbidden and forbidden.search(name):
            errors.append(f"Identifying name in tracked filename: {location}")
        if any(pattern.search(name) for pattern in SECRETS):
            errors.append(f"Potential credential in tracked filename: {location}")
        file = ROOT / name
        parts = Path(name).parts
        if (
            name == PROHIBITED_INVENTORY
            or name.startswith(("reports/", ".private/"))
            or (name.startswith("data/") and name not in FIXTURES)
            or any(part == ".env" or part.startswith(".env.") for part in parts)
            or file.suffix.lower() in PRIVATE_SUFFIXES
        ):
            errors.append(f"Unexpected private/generated path: {location}")
            continue
        if mode not in ("100644", "100755") or file.is_symlink():
            errors.append(f"Unsupported tracked file type: {location}")
            continue
        try:
            staged = git("cat-file", "blob", oid)
            audit_file(staged, location, "index", FIXTURES.get(name), forbidden, errors)
            # A clean CI checkout has identical content. Locally also inspect
            # unstaged tracked changes; no staged leak is hidden by editing the
            # working copy after staging.
            if file.is_file():
                working = file.read_bytes()
                if working != staged:
                    audit_file(working, location, "working tree", FIXTURES.get(name), forbidden, errors)
        except (ValueError, OSError):
            errors.append(f"Unable to audit tracked file: {location}")

    if errors:
        raise SystemExit("\n".join(dict.fromkeys(errors)))
    print(
        f"Public surface clean: {len(paths)} tracked files, {pattern_count} name patterns, "
        "fixtures and credentials checked."
    )


if __name__ == "__main__":
    main()
