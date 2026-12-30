# mergerarb

LLM agents that forecast whether announced cash mergers will close. The project has two goals: paper trade live deals, and measure what happens when the agents are given false information.

Work in progress. There are no forecasting or trading results yet.

## Status

Working today:

- A snapshot store that shows each run only what had been received by its date.
- A forecaster and a checker that look things up through read-only tools. Every quote they cite is checked against its source.
- One made-up deal that runs from start to finish with fake models.

Planned:

- Downloading filings from SEC EDGAR.
- Real models as forecaster and checker.
- The false-information experiment, starting with a 30-deal pilot.
- Paper trading, with results counted after all costs.

[Design decisions](docs/decisions.md) gives the reasons behind each choice.

## Try it

```bash
uv sync
uv run python -m mergerarb.demo
```

This runs one made-up deal from start to finish with fake models, so it needs no API key. It runs twice, before and after a filing arrives, to show that a run sees only what was known at the time.

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run mypy src tests
```

Copy `.env.example` to `.env` before running anything that calls SEC EDGAR or a model.
