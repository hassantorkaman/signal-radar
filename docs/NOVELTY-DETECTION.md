# Novelty and history

A recurring weekly scan needs to distinguish new buying evidence from a company that simply appeared in a previous report. The history ledger groups normalized company identities and compares recorded signals by date, type and other available identifiers.

- **NEW:** company not previously found in the applicable history.
- **UPDATED:** known company with new evidence.
- **OPEN:** previously reported company without a fresh signal, kept for review outside the main ranking.

This is heuristic identity/event matching, not a verified company master-data system. Similar names can be mislinked, and distinct names can refer to the same business. A reviewer should validate ambiguous identities.

Use the two bundled fixtures in chronological order to see the statuses change. Replay dates default to the filename date. Re-scoring does not make evidence newly published. `--dry-run` avoids ledger writes; `--no-history` bypasses novelty classification. Keep generated ledger and report files local.
