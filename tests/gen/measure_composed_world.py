"""Đo nguồn ghép theo tuần, trong bộ nhớ hoặc tệp SQLite; không gọi thuật toán lõi."""

import argparse
import hashlib
import importlib.metadata
import json
import sqlite3
import sys
from collections import Counter
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from evidentia.canon import fmt_time, parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.funds import FundBackground, load_fund_policy
from evidentia_gen.population import load_population_composition
from evidentia_gen.profiles import load_profile_policy, load_world_configuration

REPO = Path(__file__).resolve().parents[2]


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)


def source_hashes():
    return {name: hashlib.sha256((REPO / name).read_bytes()).hexdigest() for name in (
        "src/evidentia_gen/background.py", "src/evidentia_gen/background.yaml",
        "src/evidentia_gen/commerce.py", "src/evidentia_gen/commerce.yaml",
        "src/evidentia_gen/population.py", "src/evidentia_gen/operations.py",
        "src/evidentia_gen/__init__.py", "src/evidentia_gen/clock.py", "src/evidentia_gen/seed.py",
        "src/evidentia_gen/funds.py", "src/evidentia_gen/funds.yaml", "src/evidentia_gen/groups.py",
        "src/evidentia_gen/profiles.py",
        "src/evidentia/ledger.py", "src/evidentia/catalog.py", "src/evidentia/canon.py",
        "docs/dac-ta/danh-muc-su-kien.yaml", "docs/dac-ta/kich-ban.yaml", "uv.lock",
    )}


def measure(output, *, seed=31, weeks=None, storage="memory", group_appends=False,
            policy=None, composition=None, commerce=None, fund_policy=None, world_profile=None):
    """Bộ thu kiểm thử; không phải API dựng thế giới cho giao diện."""
    policy = policy or load_background_policy()
    composition = composition or load_population_composition(REPO / "docs/dac-ta/kich-ban.yaml",
                                                             population=policy.population)
    commerce = commerce or load_commerce_policy()
    weeks = policy.background_weeks + 1 if weeks is None else weeks
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if type(weeks) is not int or not 1 <= weeks <= policy.background_weeks + policy.scenario_weeks:
        raise ValueError("weeks must be inside the configured world horizon")
    if storage not in ("memory", "sqlite"):
        raise ValueError("storage must be memory or sqlite")
    if type(group_appends) is not bool:
        raise ValueError("group_appends must be boolean")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    database = output / "world.db"
    clock = SimulatedClock(policy.setup_start)
    captured_hashes = source_hashes()
    collector_hash = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    started = perf_counter()
    ledger = Ledger(database if storage == "sqlite" else ":memory:", institution_id="inst:synthetic",
                    ledger_kind="synthetic", clock=clock, seed=str(seed).encode())
    sqlite_settings = {name: ledger.db.execute("PRAGMA " + name).fetchone()[0]
                       for name in ("journal_mode", "synchronous", "secure_delete")}
    counts, balances, sequences, pending = Counter(), {}, {}, {}
    before, during, debit_before, debit_during = set(), set(), set(), set()
    cursor = written = checked = 0
    last_progress = started
    generation_seconds = audit_seconds = group_commit_seconds = 0
    checkpoints = []
    original = ledger.append

    def sizes():
        return {path.name: path.stat().st_size for path in output.glob("world.db*") if path.is_file()}

    def observe(batch, sender, expected=None):
        nonlocal written, checked, last_progress
        refs = original(batch, sender, expected)
        written += len(refs)
        checked += len(refs)
        if checked >= 1000:
            checked = 0
            now = perf_counter()
            if now - last_progress >= 20:
                progress = {"status": "generating", "events_written": written,
                            "elapsed_seconds": now - started, "file_bytes": sizes(),
                            "group_appends": group_appends, "checkpoint_committed": not group_appends}
                write_json(output / "progress.json", progress)
                print(json.dumps(progress), flush=True)
                last_progress = now
        return refs

    ledger.append = observe
    try:
        mark = perf_counter()
        world = BackgroundPopulation(seed, ledger, policy, composition=composition, commerce=commerce)
        funds = FundBackground(world, fund_policy) if fund_policy is not None else None
        generation_seconds += perf_counter() - mark
        customers = {resident.account for resident in world.residents}
        baseline = parse_time(policy.baseline_start)

        def collect():
            nonlocal cursor
            current = Counter()
            last = ledger.head()["ledger_offset"]
            while cursor < last:
                end = min(last, cursor + 5000)
                for event in ledger.scan(cursor + 1, end):
                    counts[event["type"]] += 1
                    current[event["type"]] += 1
                    assert ledger.cat.spec(event["type"])[0].family == "world"
                    if event["type"] != "PostingRecorded":
                        continue
                    p = event["payload"]
                    account = p["account_id"]
                    signed = p["amount"] * (1 if p["direction"] == "credit" else -1)
                    balances[account] = balances.get(account, 0) + signed
                    sequences[account] = sequences.get(account, 0) + 1
                    assert p["amount"] == p["amount_base"]
                    assert p["balance_after"] == balances[account]
                    assert p["posting_seq"] == sequences[account]
                    transfer = p["transfer_id"]
                    pending[transfer] = pending.get(transfer, 0) + signed
                    if pending[transfer] == 0:
                        del pending[transfer]
                    if account in customers:
                        assert balances[account] >= 0
                        occurred = parse_time(event["occurred_at"])
                        if baseline <= occurred < policy.scenario_start:
                            before.add(account)
                            if p["direction"] == "debit":
                                debit_before.add(account)
                        elif occurred >= policy.scenario_start:
                            during.add(account)
                            if p["direction"] == "debit":
                                debit_during.add(account)
                cursor = end
            assert not pending and sum(balances.values()) == 0
            assert all(world.ops.balance(account) == value for account, value in balances.items())
            return dict(sorted(current.items()))

        def advance_and_audit(until, week):
            nonlocal generation_seconds, audit_seconds
            mark = perf_counter()
            world.advance(until)
            generation_seconds += perf_counter() - mark
            mark = perf_counter()
            event_counts = collect()
            row = {"phase": "setup" if week == 0 else "week", "week": week,
                   "start": fmt_time(policy.setup_start if week == 0 else baseline + (week - 1) * WEEK),
                   "end_exclusive": fmt_time(baseline if week == 0 else baseline + week * WEEK),
                   "events_added": sum(event_counts.values()), "event_counts": event_counts,
                   "events_total": cursor, "head": ledger.head(), "file_bytes": sizes(),
                   "checkpoint_committed": not group_appends,
                   "customers_active_before": len(before), "customers_active_during": len(during),
                   "customers_debit_before": len(debit_before), "customers_debit_during": len(debit_during)}
            if week in (policy.background_weeks, weeks):
                row["chain_valid"] = ledger.verify_chain()
                assert row["chain_valid"]
            audit_seconds += perf_counter() - mark
            row["elapsed_seconds"] = perf_counter() - started
            checkpoints.append(row)
            write_json(output / "progress.json", {"status": "checkpoint", **row})
            print(json.dumps(row), flush=True)

        # Tách thời gian mở tài khoản/thu nhập ban đầu, không gộp nó vào tuần 1.
        # group() giữ nguyên từng append/recorded_at; chỉ gom commit, theo hướng dẫn Cao ở #42.
        with ledger.group() if group_appends else nullcontext():
            advance_and_audit(baseline - 1, 0)
            for week in range(1, weeks + 1):
                advance_and_audit(baseline + week * WEEK - 1, week)
            commit_started = perf_counter()
        if group_appends:
            group_commit_seconds = perf_counter() - commit_started
        assert counts["AccountOpened"] == policy.population + 1
        assert counts["MerchantOnboarded"] == composition.shops
        assert counts["BusinessProfileDeclared"] == composition.shops + composition.startups
        assert counts["BusinessProfileVerified"] == composition.shops + composition.startups
        assert len(before) == len(debit_before) == policy.population
        assert source_hashes() == captured_hashes, "source changed during measurement"
        assert hashlib.sha256(Path(__file__).read_bytes()).hexdigest() == collector_hash, "collector changed"
        for row in checkpoints:
            row["event_counts"] = {name: row["event_counts"].get(name, 0) for name in sorted(counts)}
        report = {"status": "complete", "seed": seed, "seed_use": "tuning_only", "storage": storage,
                  "world_profile": world_profile,
                  "fund_count": len(funds._funds) if funds is not None else 0,
                  "fund_policy": asdict(fund_policy) if fund_policy is not None else None,
                  "funds_held_at_end": sum(funds.ops.balance(f.pool) for f in funds._funds) if funds else 0,
                  "weeks": weeks, "generator_version": policy.version, "commerce_version": commerce.version,
                  "population": policy.population, "individuals": composition.individuals,
                  "shops": composition.shops, "startups": composition.startups,
                  "checkpoints": checkpoints, "event_counts": dict(sorted(counts.items())),
                  "events_total": cursor, "final_head": ledger.head(), "chain_valid": True,
                  "all_balances_and_sequences_match": True, "customers_never_overdraw": True,
                  "all_events_world": True, "generation_seconds": generation_seconds, "audit_seconds": audit_seconds,
                  "group_appends": group_appends, "group_commit_seconds": group_commit_seconds,
                  "sqlite_settings": sqlite_settings, "files_sha256": captured_hashes,
                  "collector_sha256": collector_hash,
                  "runtime": {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
                              "cryptography": importlib.metadata.version("cryptography"),
                              "pyyaml": importlib.metadata.version("pyyaml")},
                  "policy_snapshot": {"background": asdict(policy), "composition": asdict(composition),
                                      "commerce": asdict(commerce)},
                  "weekly_count_basis": "append counts in half-open simulation weeks; pre-baseline setup separate",
                  "limits": ["No core clustering or model evaluation; no forbidden core algorithms imported",
                             "Tuning seed, not held-out evaluation",
                             "Grouped checkpoints are uncommitted until group exit; final report follows commit and reopen",
                             "No claim of full-scale database/key byte equality; compare head hashes separately"]}
    except BaseException as error:
        write_json(output / "progress.json", {"status": "interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                                              "error_type": type(error).__name__, "error": str(error),
                                              "events_total": ledger.head()["ledger_offset"],
                                              "elapsed_seconds": perf_counter() - started, "file_bytes": sizes()})
        raise
    finally:
        ledger.db.close()
    report["file_bytes"] = sizes()
    report["database_bytes"] = database.stat().st_size if storage == "sqlite" else None
    if storage == "sqlite":
        reopened = Ledger(database, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock,
                          seed=str(seed).encode())
        try:
            assert reopened.head() == report["final_head"]
            report["persisted_head_matches"] = True
        finally:
            reopened.db.close()
    report["elapsed_seconds"] = perf_counter() - started
    write_json(output / "report.json", report)
    write_json(output / "progress.json", {"status": "complete", "events_total": cursor,
                                          "final_head": report["final_head"], "file_bytes": report["file_bytes"],
                                          "elapsed_seconds": report["elapsed_seconds"]})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=31)
    parser.add_argument("--weeks", type=int)
    parser.add_argument("--storage", choices=("memory", "sqlite"), default="memory")
    parser.add_argument("--group-appends", action="store_true", help="Gom commit bằng Ledger.group; giữ SQLite mặc định")
    parser.add_argument("--profile", choices=("full", "demo"))
    parser.add_argument("--include-funds", action="store_true")
    args = parser.parse_args()
    spec = REPO / "docs/dac-ta/kich-ban.yaml"
    policy = load_profile_policy(spec, args.profile) if args.profile else None
    composition = load_world_configuration(spec, args.profile).composition if args.profile else None
    report = measure(args.output, seed=args.seed, weeks=args.weeks, storage=args.storage,
                     group_appends=args.group_appends, policy=policy, composition=composition,
                     fund_policy=load_fund_policy() if args.include_funds else None, world_profile=args.profile)
    print(json.dumps({"complete": True, "events": report["events_total"], "output": str(args.output)}), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
