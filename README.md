# Signal Radar | Early buying-signal intelligence

**A forward-deployed AI engineering case study for capital-equipment sales.**

Industrial equipment buyers often reveal the need for new capacity long before a formal request for quotation. Signal Radar turns scattered public business events into an evidence-linked, prioritized weekly review queue. Woodworking CNC machinery is the illustrative industry; the design separates sector-specific configuration from the reusable pipeline.

This portfolio edition is an anonymized demonstration of a problem I identified, proposed to stakeholders and prototyped in a real industrial sales context. It ships fictional company records and illustrative market configurations, not customer data, internal reports, or proprietary deployments. No commercial outcomes are claimed.

[Architecture](docs/ARCHITECTURE.md) · [Engineering case study](docs/PROJECT-HISTORY.md) · [Configuration](docs/CONFIGURATION.md) · [Run guide](docs/RUNNING-FROM-THE-CONSOLE.md)

## The business problem

A sales team that learns about a new factory only after machinery has been ordered misses the opportunity to influence the specification. Relevant events are often public earlier: expansion permits, manufacturing grants, recruitment for CNC specialists, machinery auctions and relocation announcements.

Searching indiscriminately creates another problem: endless, stale or irrelevant leads. The objective is **fewer, more actionable leads that a sales reviewer can verify**.

## Solution

```mermaid
flowchart LR
    A[Governed source registry] --> B[Deterministic query plan]
    B --> C[Public-record retrieval and model-assisted extraction]
    C --> D[Schema, relevance and citation checks]
    D --> E[Explainable fit and recency scoring]
    E --> F[Persistent novelty ledger]
    F --> G[Ranked leads and market context]
    G --> H[Reviewer feedback]
    H --> I[Outcome review and source yield]
    I --> A
```

| Component | Engineering decision |
| --- | --- |
| Source governance | Approved sources, deterministic tier rotation, query budget and a reproducible manifest |
| Hybrid AI pipeline | Model-assisted evidence extraction; conventional Python handles selection, scoring, grouping and reporting |
| Evidence quality | Validate event dates, distinguish company events from market news, check citation mention where pages are accessible |
| Lead prioritization | Signal strength × recency × regional fit × company fit × process fit |
| Novelty | Distinguish new evidence, updated opportunities and previously reported open leads |
| Human workflow | Local console, per-lead explanation, structured sales feedback and candidate-source approval |
| Evaluation | Retrospective public evidence as a lower bound on observed outcomes, not a conversion or ROI claim |

## See the demo

The supplied fixture data contains two fictitious weeks. The maintainer uses the following steps to replay both weeks and verify the ranking and novelty ledger. No account, API credential or live web search is required. As specified by the existing license, external reviewers need permission before executing the code.

```bash
python -m venv .venv
# Activate the environment using the convention for your operating system.
python -m pip install -r requirements.txt
python run.py --offline data/signals-2026-09-28.json
python run.py --offline data/signals-2026-10-05.json
python run.py --console
```

Open `reports/console.html` for a static dashboard, or run the local console:

```bash
python run.py --serve
# http://127.0.0.1:8765
```

The local interface can preview a market/region-specific plan and replay saved data. Live collection uses the Claude API through the Anthropic Python SDK for model-assisted research and structured extraction. It is optional, requires separate dependencies and credentials, and is outside this offline demonstration.

```bash
python run.py --plan --as-of 2026-09-28
python run.py --config config-us.yaml --plan --as-of 2026-09-28
python run.py --offline data/signals-2026-09-28.json --regions ON,QC --dry-run
```

## Example: signal strength is not customer fit

![Verified two-week synthetic replay with initial ranking and novelty states](docs/synthetic-replay.svg)

In the synthetic dataset, a distributor has two substantial corporate events. A simple event-weighting model would place it ahead of the targeted manufacturers. Company/process-fit scoring reduces its priority without discarding the evidence. A genuine cabinet or millwork manufacturer keeps its rank. Funding programmes and industry statistics are rendered separately so that market information cannot masquerade as a prospect.

The second fictional week introduces new information and repeats some previously reported companies. The ledger separates NEW and UPDATED opportunities from OPEN items to avoid claiming the same lead twice.

## Quality and operational boundaries

- Five existing offline test suites cover 315 checks: source governance, deterministic planning, retrieval parsers, history, scoring, fit, citations and CLI smoke coverage.
- CI exercises Python 3.10 and 3.12 and the two-week synthetic demonstration. The [public release guard](docs/PUBLIC_RELEASE.md) audits identifiers, credentials, fixtures and private paths using a private inventory outside source control.
- The sample source registry has 18 illustrative entries. Actual live coverage, source availability and budget depend on configuration and provider access.
- Query budgets bound planned search requests; they do not guarantee monetary spend. There is no validated live cost or ROI claim in this edition.
- Accessible pages can be checked for distinctive company-name tokens; blocked pages remain unverified rather than treated as confirmed matches.
- Human qualification and real outcome tracking are required. The public demonstration is not a production deployment or an automated decision system.

## Repository layout

| Path | Purpose |
| --- | --- |
| `run.py` | CLI and end-to-end orchestration |
| `radar/` | Collection, validation, scoring, ledger, console and measurement modules |
| `tests/` | Original offline regression suites |
| `config*.yaml` | Illustrative markets and scoring parameters |
| `sources/registry.yaml` | Example source catalogue and approval metadata |
| `data/signals-*.json` | Two fictional fixtures |
| `docs/` | Architecture, methodology and operating guidance |

## License

Source-visible portfolio sample. The existing [license](LICENSE.txt) reserves all rights; this is not an open-source license. Reviewers may inspect the code and documentation. Any use beyond the license requires the copyright holder's permission.
