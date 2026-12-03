from pathlib import Path

import pytest

from tests.gen.measure_funds_core import parse_args, summarize_timings


def test_measure_funds_core_parser_defaults_and_overrides():
    defaults = parse_args(["--output", "luu-tru/fc-demo"])
    assert defaults.output == Path("luu-tru/fc-demo")
    assert defaults.profile == "demo"
    assert defaults.seed == 31
    assert defaults.days is None
    assert defaults.storage == "sqlite"
    assert defaults.include_funds is True
    assert defaults.group_appends is True

    custom = parse_args([
        "--output", "out",
        "--profile", "full",
        "--seed", "17",
        "--days", "7",
        "--storage", "memory",
        "--no-include-funds",
        "--no-group-appends",
    ])
    assert custom.profile == "full"
    assert custom.seed == 17
    assert custom.days == 7
    assert custom.storage == "memory"
    assert custom.include_funds is False
    assert custom.group_appends is False


@pytest.mark.parametrize("argv", [
    ["--output", "out", "--profile", "small"],
    ["--output", "out", "--seed", "-1"],
    ["--output", "out", "--days", "0"],
])
def test_measure_funds_core_parser_rejects_invalid_arguments(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)


def test_measure_funds_core_summarize_timings():
    with pytest.raises(ValueError, match="empty"):
        summarize_timings([])

    records = [
        {
            "day": i + 1,
            "until": 1000 + i,
            "advance_seconds": 0.1 * (i + 1),
            "core_seconds": 0.2 * (i + 1),
            "combined_seconds": 0.3 * (i + 1),
            "events_added": 100 + i,
            "alerts_raised": i % 2,
        }
        for i in range(10)
    ]
    summary = summarize_timings(records)
    assert summary["days"] == 10
    assert summary["total_events_added"] == sum(100 + i for i in range(10))
    assert summary["total_alerts_raised"] == 5
    assert summary["days_combined_over_2s"] == 4  # days 7..10: 2.1, 2.4, 2.7, 3.0
    assert summary["advance"]["min_seconds"] == pytest.approx(0.1)
    assert summary["advance"]["max_seconds"] == pytest.approx(1.0)
    assert summary["advance"]["median_seconds"] == pytest.approx(0.55)
    assert summary["core"]["p95_seconds"] == pytest.approx(2.0)
    assert summary["combined"]["total_seconds"] == pytest.approx(sum(0.3 * (i + 1) for i in range(10)))
