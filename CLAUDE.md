# mergerarb

Merger-arbitrage paper trading with LLM agents, plus an experiment that corrupts one fact per deal and measures how far the forecast moves and whether the checker catches it.

Read `docs/decisions.md` before changing a design choice, and add an entry there when one is made or reversed.

## Commands

```bash
uv sync                    # install the locked environment
uv run pytest              # tests
uv run ruff format .       # format
uv run ruff check .        # lint
uv run mypy src tests      # strict type check
uv run python -m mergerarb.demo  # run one made-up deal, start to finish
```

CI runs all four checks on every push. Run them locally before committing. Add dependencies with `uv add`, never by editing `uv.lock`.

## Layout

- `src/mergerarb/schemas.py`: data contracts. Agent outputs hold what a model may decide; run records hold what the harness knows.
- `src/mergerarb/store.py`: the snapshot store. Every save and lookup goes through it, and checks between records run here.
- `src/mergerarb/tools.py`: read-only lookups for one deal at one moment.
- `src/mergerarb/agents.py`: the model interface, role settings and tool loop.
- `src/mergerarb/runner.py`: runs the forecaster and checker and saves their records.
- `src/mergerarb/stub.py`: fake models that follow a script.
- `src/mergerarb/demo.py`, `demo_deal.py`: a made-up deal and the command that runs it.
- `tests/factories.py`: valid example payloads. Tests override single fields to build invalid cases.
- `docs/decisions.md`: design choices and the reasons for them.

## Rules

- **Point in time:** a run may only see documents where `received_at <= as_of`. The harness sets `as_of`; a model never does. All datetimes are timezone-aware.
- **Document IDs** are SHA-256 hashes of the content, so an edited copy always has a different ID.
- **Records are immutable.** Correct a mistake with a new record, not an edit.
- **Reject changed meaning, forgive formatting.** Unknown fields and unknown labels fail; capitalization and spacing in labels do not.
- **Money is `Decimal`,** never `float`.
- **LLMs never size or place trades.** Sizing, limits and orders are plain code.
- **Tests never call a live model or a live website.** Use the stub model and saved responses.
- **Secrets live in `.env`,** which is git-ignored. `data/` is git-ignored too.
- **EDGAR:** at most 10 requests a second, with a declared user agent from `SEC_USER_AGENT`.

## Commits

Keep commits small. The message says what changed and why.
