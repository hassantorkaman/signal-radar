# Architecture

Signal Radar is a local-first buying-intelligence pipeline for an illustrative manufacturer of woodworking CNC equipment. The program remains configurable by country, region, sector and signal type. The model is an extraction component, not the scoring authority.

| Layer | Files | Responsibility |
| --- | --- | --- |
| Configuration | `config*.yaml`, `sources/registry.yaml` | Industry vocabulary, market/region scope, scoring weights, source status, query budget |
| Query planning | `radar/search.py` | Eligible sources, periodic rotation, expanded queries, registry fingerprint and manifest |
| Retrieval | `radar/fetcher.py`, `radar/collect.py` | Public listings/feed retrieval, configured model-assisted searches and structured candidate data |
| Validation | `radar/sources.py`, `radar/citations.py`, `radar/process_fit.py` | Record validation, non-company screening, citation-text check, process fit |
| Prioritization | `radar/score.py` | Deterministic event points, configurable aggregation, tiers and explanations |
| History | `radar/history.py` | Normalize company identity, match evidence, store history, label NEW / UPDATED / OPEN |
| Delivery | `radar/report.py`, `radar/console.py`, `radar/server.py` | Markdown, HTML, machine-readable lead reports and a loopback-only console |
| Learning loop | `radar/feedback.py`, `radar/yield_tracker.py`, `radar/discover.py`, `radar/outcomes.py` | Reviewer responses, source yield, candidate review, retrospective outcome evidence |

## Data flow and contract

A collected signal includes a company or market-level subject, signal type, region, date, company type, summary, URL and source ID. Validation and reporting retain evidence and explicit rejection or review reasons. Existing offline fixtures contain fictional records.

Event points are computed as:

`signal weight × recency × region boost × company fit × process fit`

The company score combines the points with the selected aggregation policy and a distinct-signal bonus. This is a heuristic prioritization score, not a probability of purchase. Configuration controls weighting and thresholds; scores across markets are not directly calibrated.

## Reproducibility and safety

Query planning is deterministic for a given registry, configuration and date. Live results still vary with the web, source availability and model output. Offline replay bypasses live collection and page fetching. The dashboard is local, not a hosted multi-user product. Live use requires credential management, source-terms review, a privacy review and independent quality measurement. Unreadable evidence is labelled unverified; an accessible page mentioning a name is necessary evidence, not proof of an event.
