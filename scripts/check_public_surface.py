"""Validate that only the approved illustrative fixture files are tracked."""
import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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
paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
errors = [f"Missing illustrative fixture: {name}" for name in FIXTURES if name not in paths]
for name in filter(None, paths):
    file = ROOT / name
    parts = Path(name).parts
    if (
        name.startswith(("reports/", ".private/"))
        or (name.startswith("data/") and name not in FIXTURES)
        or any(part == ".env" or part.startswith(".env.") for part in parts)
        or file.suffix.lower() in PRIVATE_SUFFIXES
    ):
        errors.append(f"Unexpected private/generated path: {name}")
        continue
    if file.is_file():
        content = file.read_bytes()
        if name in FIXTURES and hashlib.sha256(content).hexdigest() != FIXTURES[name]:
            errors.append(f"Illustrative fixture changed: {name}")
        text = content.decode("utf-8", errors="ignore")
        if any(pattern.search(text) for pattern in SECRETS):
            errors.append(f"Potential credential: {name}")
if errors:
    raise SystemExit("\n".join(errors))
print("Public fixture and credential checks passed.")
