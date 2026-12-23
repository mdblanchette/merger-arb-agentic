# mergerarb

A merger-arbitrage system that paper trades live cash deals using LLM agents, plus an experiment on what happens when those agents are fed bad information.

Work in progress.

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run mypy src tests
```

Copy `.env.example` to `.env` before running anything that calls SEC EDGAR or a model.
