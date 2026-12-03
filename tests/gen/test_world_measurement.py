"""Báo cáo phải phân tuần thật, tách setup và xác nhận tệp ghi được mở lại."""

import json
from dataclasses import replace

import pytest

from evidentia_gen.background import BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.population import PopulationComposition
from tests.gen.measure_composed_world import measure


def run(output, storage="memory", **kwargs):
    policy = replace(load_background_policy(), population=12, background_weeks=2, scenario_weeks=2)
    return measure(output, storage=storage, policy=policy, composition=PopulationComposition(12, 3, 1),
                   commerce=load_commerce_policy(), **kwargs)


def test_N8_measurement_separates_setup_from_weeks_and_counts_every_event(tmp_path):
    report = run(tmp_path / "report", weeks=3)
    setup, *weeks = report["checkpoints"]
    assert setup["phase"] == "setup" and setup["week"] == 0
    assert setup["event_counts"]["AccountOpened"] == 14     # 12 khách, clearing, tài khoản merchant của startup
    assert all(row["event_counts"]["AccountOpened"] == 0 for row in weeks)
    assert [row["week"] for row in weeks] == [1, 2, 3]
    assert len({name for row in report["checkpoints"] for name in row["event_counts"]}) == len(report["event_counts"])
    for name, total in report["event_counts"].items():
        assert sum(row["event_counts"][name] for row in report["checkpoints"]) == total
    previous = 0
    for row in report["checkpoints"]:
        assert sum(row["event_counts"].values()) == row["events_added"]
        assert row["events_total"] - previous == row["events_added"]
        previous = row["events_total"]
    assert previous == report["events_total"] == report["final_head"]["ledger_offset"]
    assert setup["end_exclusive"] == weeks[0]["start"]
    assert weeks[-1]["customers_active_during"] == 12
    assert report["chain_valid"] and report["customers_never_overdraw"]
    saved = json.loads((tmp_path / "report/report.json").read_text(encoding="utf-8"))
    assert saved["final_head"] == report["final_head"]


def test_T2_measurement_head_matches_fresh_runs_and_sqlite_storage(tmp_path):
    first = run(tmp_path / "first", weeks=1)
    second = run(tmp_path / "second", weeks=1, group_appends=True)
    sqlite = run(tmp_path / "sqlite", storage="sqlite", weeks=1)
    grouped = run(tmp_path / "grouped", storage="sqlite", group_appends=True, weeks=1)
    assert first["final_head"] == second["final_head"] == sqlite["final_head"] == grouped["final_head"]
    assert first["event_counts"] == sqlite["event_counts"]
    assert sqlite["persisted_head_matches"]
    assert sqlite["database_bytes"] == (tmp_path / "sqlite/world.db").stat().st_size > 0
    assert sqlite["file_bytes"]["world.db.keys"] > 0
    assert sqlite["sqlite_settings"]["synchronous"] == 2
    assert grouped["sqlite_settings"] == sqlite["sqlite_settings"]
    assert grouped["sqlite_settings"]["journal_mode"] == "delete"
    assert grouped["persisted_head_matches"]
    assert all(not row["checkpoint_committed"] for row in grouped["checkpoints"])
    assert all(row["checkpoint_committed"] for row in sqlite["checkpoints"])
    assert "world.db-journal" not in grouped["file_bytes"]


def test_N8_invalid_group_flag_rejected_before_output(tmp_path):
    with pytest.raises(ValueError, match="group_appends"):
        run(tmp_path / "invalid", group_appends="true", weeks=1)
    assert not (tmp_path / "invalid").exists()


def test_N8_measurement_preserves_existing_output(tmp_path):
    output = tmp_path / "existing"
    output.mkdir()
    sentinel = output / "report.json"
    sentinel.write_text("previous run", encoding="utf-8")
    with pytest.raises(FileExistsError):
        run(output, weeks=1)
    assert sentinel.read_text(encoding="utf-8") == "previous run"


@pytest.mark.parametrize("weeks", [0, -1, True, 5, 1.5])
def test_N8_invalid_measurement_horizon_rejected_before_output(tmp_path, weeks):
    output = tmp_path / "invalid"
    with pytest.raises(ValueError, match="weeks"):
        run(output, weeks=weeks)
    assert not output.exists()


@pytest.mark.parametrize("group_appends", [False, True])
def test_N8_measurement_failure_is_not_reported_as_complete(tmp_path, monkeypatch, group_appends):
    def failure(self, until):
        raise RuntimeError("synthetic test failure")

    monkeypatch.setattr(BackgroundPopulation, "advance", failure)
    output = tmp_path / "failed"
    with pytest.raises(RuntimeError, match="synthetic test failure"):
        run(output, weeks=1, group_appends=group_appends)
    progress = json.loads((output / "progress.json").read_text(encoding="utf-8"))
    assert progress["status"] == "failed"
    assert not (output / "report.json").exists()
