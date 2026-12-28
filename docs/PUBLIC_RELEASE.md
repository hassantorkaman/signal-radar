# Public release guard

The portfolio publishes synthetic fixtures, not live records or an inventory of
real entities. The public-surface script checks tracked filenames and UTF-8
content (including SVG), the exact approved fixture digests, credential
patterns, and private/generated paths. It audits the staged index and local
tracked changes. It reports only redacted locations and line numbers, never
matched identifying names or credentials.

## Maintainer setup

The private identifying-name inventory must remain outside source control.
Configure the repository Actions secret `SIGNAL_RADAR_FORBIDDEN_NAMES` with the
maintainer's multiline literal inventory (at least 62 distinct names, one per
line; blank lines and comment lines beginning with `#` are permitted). Never
commit the inventory to the repository, even temporarily.

For a local release check, place the inventory at
`.private/forbidden-names.txt` (ignored by Git), or provide it through the same
environment variable. Stage intended release files and run:

```bash
python scripts/check_public_surface.py
```

Missing, empty, duplicate, or insufficient inventories fail the audit rather
than silently disabling name checks. The local fallback is not accepted inside
Actions. Adding a tracked private inventory also fails the guard.

## CI behavior and limits

The workflow provides the private secret only to the release-surface step on
trusted push and manual runs. Pull-request runs do not receive it and fail
closed at that step; the offline tests still run. Do not expose repository
secrets to untrusted code by using a privileged pull-request workflow. Review
changes to the workflow and guard as security-sensitive changes.

Run the local check before each public push. CI detects a leak after a push;
it does not undo an exposure or inspect the entire Git history. The guard
checks known identifying terms and common credential formats, and is not a
substitute for human review or a comprehensive secret scanner. It does not
perform OCR or unpack embedded binary assets.
