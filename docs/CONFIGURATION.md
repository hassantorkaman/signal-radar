# Configuration

Three example configurations demonstrate market and regional scoping. Values are illustrative, not actual territory or sales data.

| Setting | Meaning |
| --- | --- |
| `model` | Model identifier for the optional live provider |
| `max_searches_per_run` / `search` | Planned search budget and selection rules |
| `industries`, `regions.boosts`, `regions_filter` | Sector and geographic scope |
| `signal_weights`, `recency_decay` | Event strength and age multipliers |
| `company_fit`, process-fit rules | Target-business and manufacturing-process suitability |
| `scoring`, `multi_signal_bonus`, `tiers` | Aggregation, distinct-type bonus and report bands |
| `market_levers`, `context_company_types` | Context excluded from ranked leads |
| `search_registry` | Approved source catalogue used by planning |
| `history` | Novelty and repeated-event handling |

Quote YAML region codes such as `"ON"`. Inspect the generated plan before executing a live search. Changes to weighting and thresholds should be tested on fixtures and qualified by human reviewers before live adoption. A search-count limit is not a monetary budget.

```bash
python run.py --config config-us.yaml --plan --as-of 2026-09-28
python run.py --plan --regions ON,QC --industries wood
```
