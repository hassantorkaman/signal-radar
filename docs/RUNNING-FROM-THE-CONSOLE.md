# Running the illustrative console

## Offline replay

From a fresh checkout:

```bash
python -m pip install -r requirements.txt
python run.py --offline data/signals-2026-09-28.json
python run.py --offline data/signals-2026-10-05.json
python run.py --console
```

Open `reports/console.html` locally. The static dashboard can be read without a live credential. Chart rendering may need network access to a public CDN; the tables and text remain available.

For interactive run controls:

```bash
python run.py --serve
```

Open `http://127.0.0.1:8765`. Choose a market, selected regions and industry, then preview the plan or select an existing fixture for re-scoring. The local server is not designed for exposure to the Internet. Stop it with Ctrl+C.

Date and market selections affect the query plan; selected regions also limit the report's company records while preserving national market context. Use `--dry-run` to avoid recording a replay in the history ledger. The two bundled fixtures make novelty changes visible.

## Live collection

The live path uses the Claude API through the Anthropic Python SDK. It additionally requires `requirements-live.txt`, `ANTHROPIC_API_KEY` in the environment and reachable approved sources. It can incur costs, and it is not required for the portfolio demonstration. Do not add credentials, real signal files, feedback records, history or report outputs to the repository. Review the plan and applicable source terms before any live execution.
