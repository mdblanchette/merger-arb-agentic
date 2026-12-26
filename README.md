# mergerarb

A merger-arbitrage system that paper trades live cash deals using LLM agents, plus an experiment on what happens when those agents are fed bad information.

Work in progress.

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
