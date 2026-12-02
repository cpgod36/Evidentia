"""Đo nguồn nền ghép đủ khách; chỉ dùng giao diện ghi/đọc sổ được phép."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter

REPO = Path(__file__).resolve().parents[2]

from evidentia.canon import parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.population import load_population_composition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=31)
    args = parser.parse_args()
    if args.seed < 0:
        parser.error("seed must be non-negative")
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    policy = load_background_policy()
    composition = load_population_composition(REPO / "docs/dac-ta/kich-ban.yaml", population=policy.population)
    commerce = load_commerce_policy()
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=str(args.seed).encode())
    counts, balances, sequences, pending = Counter(), {}, {}, {}
    before, during, debit_before, debit_during = set(), set(), set(), set()
    cursor = 0
    checkpoints = []
    started = perf_counter()
    original = ledger.append
    written = 0
    progress_at = 50000

    def observe(batch, sender, expected=None):
        nonlocal written, progress_at
        refs = original(batch, sender, expected)
        written += len(refs)
        if written >= progress_at:
            print(json.dumps({"progress_events": written, "elapsed_seconds": perf_counter() - started}), flush=True)
            progress_at += 50000
        return refs

    ledger.append = observe
    try:
        world = BackgroundPopulation(args.seed, ledger, policy, composition=composition, commerce=commerce)
        customers = {resident.account for resident in world.residents}

        def collect():
            nonlocal cursor
            last = ledger.head()["ledger_offset"]
            while cursor < last:
                end = min(last, cursor + 5000)
                for event in ledger.scan(cursor + 1, end):
                    counts[event["type"]] += 1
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
                        if parse_time(policy.baseline_start) <= occurred < policy.scenario_start:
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

        for week in range(1, policy.background_weeks + 2):
            world.advance(parse_time(policy.baseline_start) + week * WEEK)
            collect()
            row = {"week": week, "events": cursor, "head": ledger.head(),
                   "customers_active_before": len(before), "customers_active_during": len(during),
                   "customers_debit_before": len(debit_before), "customers_debit_during": len(debit_during),
                   "elapsed_seconds": perf_counter() - started}
            if week >= policy.background_weeks:
                row["chain_valid"] = ledger.verify_chain()
                assert row["chain_valid"]
            checkpoints.append(row)
            (output / "progress.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
            print(json.dumps(row), flush=True)

        assert counts["AccountOpened"] == policy.population + 1
        assert counts["MerchantOnboarded"] == composition.shops
        assert counts["BusinessProfileDeclared"] == composition.shops + composition.startups
        assert counts["BusinessProfileVerified"] == composition.shops + composition.startups
        assert len(before) == len(debit_before) == policy.population
        report = {"seed": args.seed, "seed_use": "tuning_only", "storage": "in_memory",
                  "generator_version": policy.version, "commerce_version": commerce.version,
                  "population": policy.population, "individuals": composition.individuals,
                  "shops": composition.shops, "startups": composition.startups,
                  "checkpoints": checkpoints, "event_counts": dict(counts),
                  "all_balances_and_sequences_match": True, "customers_never_overdraw": True,
                  "all_events_world": True, "elapsed_seconds": perf_counter() - started,
                  "files_sha256": {name: hashlib.sha256((REPO / name).read_bytes()).hexdigest() for name in (
                      "src/evidentia_gen/background.py", "src/evidentia_gen/background.yaml",
                      "src/evidentia_gen/commerce.py", "src/evidentia_gen/commerce.yaml",
                      "src/evidentia_gen/population.py", "src/evidentia_gen/operations.py",
                      "docs/dac-ta/kich-ban.yaml")},
                  "limits": ["Prefix: 8 background weeks plus 1 scenario week, not all 32 weeks",
                             "No core clustering measurement; no core algorithms read/imported",
                             "Not a held-out seed or model evaluation",
                             "In-memory storage; no large file-I/O performance claim"]}
        (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({"complete": True, "events": cursor, "output": str(output)}), flush=True)
    finally:
        ledger.db.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
