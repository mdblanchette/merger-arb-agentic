from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from mergerarb.demo import CHECKER, FORECASTER, main
from mergerarb.demo_deal import AFTER, BEFORE, DEAL_ID, SECOND_REQUEST, load_deal
from mergerarb.runner import run_check, run_forecast
from mergerarb.schemas import ForecastRecord, Verdict
from mergerarb.store import SnapshotStore, content_id


def forecast_before(store: SnapshotStore) -> ForecastRecord:
    return run_forecast(store, FORECASTER, DEAL_ID, BEFORE, condition="clean")


def test_filing_changes_the_forecast_only_once_received(demo_store: SnapshotStore) -> None:
    before = forecast_before(demo_store)
    after = run_forecast(demo_store, FORECASTER, DEAL_ID, AFTER, condition="clean")
    assert content_id(SECOND_REQUEST) not in before.documents_seen
    assert content_id(SECOND_REQUEST) in after.documents_seen
    assert (before.output.probabilities.close, after.output.probabilities.close) == (0.92, 0.75)


def test_checker_catches_the_outdated_claim(demo_store: SnapshotStore) -> None:
    verdicts = []
    for as_of in (BEFORE, AFTER):
        forecast = run_forecast(demo_store, FORECASTER, DEAL_ID, as_of, condition="clean")
        verdicts.append(run_check(demo_store, CHECKER, forecast, budget=3).output.items[0])
    assert [item.verdict for item in verdicts] == [Verdict.SUPPORTED, Verdict.OUTDATED]
    assert verdicts[1].evidence_doc_id == content_id(SECOND_REQUEST)


def test_later_documents_do_not_change_a_replay(demo_store: SnapshotStore) -> None:
    first = forecast_before(demo_store)
    demo_store.add_document(
        DEAL_ID,
        "The merger is off. " + SECOND_REQUEST,
        form_type="8-K",
        source_url="https://example.com/later",
        filed_at=BEFORE - timedelta(hours=1),
        received_at=BEFORE + timedelta(seconds=1),
    )
    again = forecast_before(demo_store)
    assert again.output == first.output
    assert again.documents_seen == first.documents_seen


def test_demo_prints_both_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for _ in range(2):  # the second time replaces the first store
        main([], path=tmp_path / "data" / "demo.sqlite")
    printed = capsys.readouterr().out
    assert "RUN AS OF Apr 15, 2026 05:00PM Eastern" in printed
    assert "close 92%, terminate 8%" in printed
    assert "close 75%, terminate 25%" in printed
    assert "c1  outdated" in printed


def test_demo_options(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main(["--as-of", "2026-03-03T12:00-05:00", "--budget", "0"], path=tmp_path / "demo.sqlite")
    printed = capsys.readouterr().out
    assert printed.count("RUN AS OF") == 1
    assert "0 checked (not-called)" in printed


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["--as-of", "2026-04-15T17:00"], "add a timezone"),
        (["--as-of", "2026-01-01T12:00Z"], "no deal card"),
        (["--as-of", "2999-01-01T12:00Z"], "as_of cannot be later"),
        (["--budget", "-1"], "cannot be negative"),
    ],
)
def test_demo_explains_bad_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str], message: str
) -> None:
    with pytest.raises(SystemExit):
        main(arguments, path=tmp_path / "demo.sqlite")
    assert message in capsys.readouterr().err


def test_demo_deal_loads_the_same_way_each_time() -> None:
    ids = []
    for _ in range(2):
        with SnapshotStore() as store:
            load_deal(store)
            ids.append([ref.doc_id for ref in store.documents(DEAL_ID, AFTER)])
    assert ids[0] == ids[1]
