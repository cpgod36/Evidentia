"""Đo thời gian từng ngày của bộ sinh quỹ nhóm cùng lõi phát hiện (CoreRun).

Chạy từ repo:
uv run python -m tests.gen.measure_funds_core --profile demo --output luu-tru/funds-core-demo
Không gọi model, không đọc đáp án riêng, không đọc mã nguồn lõi ngoài API được cấp phép.
"""

import argparse
import json
import math
import platform
import statistics
import sys
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter

from evidentia.ledger import Ledger
from evidentia.run_core import CoreRun, install, load_setup
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY
from evidentia_gen.checkpoint import file_sha256, source_fingerprints
from evidentia_gen.profiles import build_background, load_profile_policy

REPO = Path(__file__).resolve().parents[2]


def _percentile_95(values: list[float]) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[index]


def _series_summary(values: list[float]) -> dict:
    return {
        "count": len(values),
        "total_seconds": sum(values),
        "mean_seconds": statistics.fmean(values),
        "min_seconds": min(values),
        "median_seconds": statistics.median(values),
        "p95_seconds": _percentile_95(values),
        "max_seconds": max(values),
    }


def summarize_timings(records: list[dict]) -> dict:
    if not records:
        raise ValueError("daily records must not be empty")
    required = ("advance_seconds", "core_seconds", "combined_seconds", "events_added", "alerts_raised")
    for row in records:
        if any(key not in row for key in required):
            raise ValueError("daily record missing required timing or event fields")
    combined = [float(row["combined_seconds"]) for row in records]
    return {
        "days": len(records),
        "advance": _series_summary([float(row["advance_seconds"]) for row in records]),
        "core": _series_summary([float(row["core_seconds"]) for row in records]),
        "combined": _series_summary(combined),
        "days_combined_over_2s": sum(1 for value in combined if value > 2.0),
        "total_events_added": sum(int(row["events_added"]) for row in records),
        "total_alerts_raised": sum(int(row["alerts_raised"]) for row in records),
    }


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", choices=("demo", "full"), default="demo")
    parser.add_argument("--seed", type=int, default=31)
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--storage", choices=("sqlite", "memory"), default="sqlite")
    parser.add_argument("--include-funds", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--group-appends", action=argparse.BooleanOptionalAction, default=True)
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.seed < 0:
        parser.error("--seed must be non-negative")
    if args.days is not None and args.days <= 0:
        parser.error("--days must be positive")
    return args


def _step_ledger_stats(ledger: Ledger, prev_offset: int) -> tuple[dict, int, int]:
    head = ledger.head()
    end_offset = head["ledger_offset"]
    if end_offset > prev_offset:
        alerts = len(ledger.scan(start=prev_offset + 1, end=end_offset, type_="AlertRaised"))
    else:
        alerts = 0
    return head, end_offset - prev_offset, alerts


def measure_funds_core(
    *,
    output: Path,
    profile: str = "demo",
    seed: int = 31,
    days: int | None = None,
    storage: str = "sqlite",
    include_funds: bool = True,
    group_appends: bool = True,
    spec: Path | None = None,
) -> dict:
    spec_path = spec if spec is not None else REPO / "docs/dac-ta/kich-ban.yaml"
    policy = load_profile_policy(spec_path, profile)
    max_days = policy.scenario_weeks * 7
    measured_days = max_days if days is None else days
    if not 1 <= measured_days <= max_days:
        raise ValueError(f"days must be within 1..{max_days} for profile {profile}")

    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    sources = source_fingerprints(spec_path)
    setup = load_setup(
        [(str(REPO / "docs/dac-ta/goi-ponzi.yaml"), str(REPO / "packs/ponzi/code.py"))],
        str(REPO / "packs/ponzi/policy.yaml"),
        str(REPO / "packs/ponzi/g.yaml"),
    )
    clock = SimulatedClock(policy.setup_start)
    db_target: str | Path = ":memory:" if storage == "memory" else output / "world.db"
    ledger = Ledger(db_target, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=clock, seed=str(seed).encode())
    try:
        world = build_background(seed, ledger, specification=spec_path, profile=profile, include_funds=include_funds)
        install(ledger, setup)
        run = CoreRun(ledger, setup)
        installed_offset = ledger.head()["ledger_offset"]

        bg_until = policy.scenario_start - 1
        t_bg0 = perf_counter()
        t_bg_adv0 = perf_counter()
        with (ledger.group() if group_appends else nullcontext()):
            world.advance(bg_until)
        bg_adv_s = perf_counter() - t_bg_adv0
        t_bg_core0 = perf_counter()
        run.day(bg_until)
        bg_core_s = perf_counter() - t_bg_core0
        bg_combined_s = perf_counter() - t_bg0
        bg_head, bg_events, bg_alerts = _step_ledger_stats(ledger, installed_offset)
        background_summary = {
            "until": bg_until,
            "advance_seconds": bg_adv_s,
            "core_seconds": bg_core_s,
            "combined_seconds": bg_combined_s,
            "events_added": bg_events,
            "alerts_raised": bg_alerts,
            "head": bg_head,
        }

        daily_records: list[dict] = []
        prev_offset = bg_head["ledger_offset"]
        for day in range(1, measured_days + 1):
            until = min(clock.now_us() + DAY, policy.end - 1)
            t0 = perf_counter()
            t_adv0 = perf_counter()
            with (ledger.group() if group_appends else nullcontext()):
                world.advance(until)
            adv_s = perf_counter() - t_adv0
            t_core0 = perf_counter()
            run.day(until)
            core_s = perf_counter() - t_core0
            combined_s = perf_counter() - t0
            head, events_added, alerts_raised = _step_ledger_stats(ledger, prev_offset)
            prev_offset = head["ledger_offset"]
            daily_records.append({
                "day": day,
                "until": until,
                "advance_seconds": adv_s,
                "core_seconds": core_s,
                "combined_seconds": combined_s,
                "events_added": events_added,
                "alerts_raised": alerts_raised,
                "head": head,
            })
            if day % 7 == 0 or day == measured_days:
                write_json(output / "progress.json", {"status": "running", "day": day, "total_days": measured_days})

        assert ledger.verify_chain()
        assert sources == source_fingerprints(spec_path), "source changed during measurement"
        fund_bg = getattr(world, "_fund_background", None)
        report = {
            "status": "complete",
            "profile": profile,
            "seed": seed,
            "seed_use": "tuning_only" if seed == 31 else "specified",
            "scope": {
                "customers": len(world.residents),
                "funds": len(fund_bg._funds) if fund_bg is not None else 0,
                "include_funds": include_funds,
                "background_weeks": policy.background_weeks,
                "scenario_weeks": policy.scenario_weeks,
                "days_measured": measured_days,
                "storage": storage,
                "group_appends": group_appends,
            },
            "background": background_summary,
            "summary": summarize_timings(daily_records),
            "daily": daily_records,
            "head": ledger.head(),
            "sources": sources,
            "collector_sha256": file_sha256(__file__),
            "platform": {
                "system": platform.system(),
                "release": platform.release(),
                "machine": platform.machine(),
                "python": sys.version.split()[0],
            },
            "limits": [
                "perf_counter wall-clock time on local host, not an isolated hardware benchmark",
                "No model calls and no private answers used",
                "Measures background + CoreRun.day(until) only, without scenario injection or web API",
            ],
        }
    finally:
        ledger.db.close()

    if storage == "sqlite":
        report["database_bytes"] = Path(db_target).stat().st_size
    write_json(output / "report.json", report)
    write_json(output / "progress.json", {"status": "complete", "head": report["head"]})
    return report


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    report = measure_funds_core(
        output=args.output,
        profile=args.profile,
        seed=args.seed,
        days=args.days,
        storage=args.storage,
        include_funds=args.include_funds,
        group_appends=args.group_appends,
    )
    print(json.dumps({
        "status": report["status"],
        "profile": report["profile"],
        "days": report["scope"]["days_measured"],
        "summary": report["summary"],
        "head": report["head"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
