# Source governance

The example registry contains 18 entries, including public-sector source categories and fictional trade-source endpoints. It is a representative catalogue, not a verified production source list.

Each source has a stable ID, market/region and industry tags, access method, approval state, tier, rank and yield information. Query planning selects eligible approved sources using the configured date, tier rotation, industry and region. The manifest records the registry fingerprint and planned queries.

`fetch`, `api` and `search` indicate preferred collection paths. A registry entry is not a guarantee that a source is available or that a dedicated direct-API connector exists. Candidate discovery and approval support source governance. The yield tracker records validated signal contribution and supports retirement decisions, with exemptions defined by the implementation.

```bash
python run.py --sources
python run.py --plan --as-of 2026-09-28
```

Discovery and any live fetch are optional and may make external requests. Review candidate source relevance, permissible access and evidence quality before approving them.
