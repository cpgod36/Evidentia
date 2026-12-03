"""CLI to build a K1 background world, verify invariants, and seal external answers (L3)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.answers import SeedUse, validate_output_dir, verify_sealed_answers
from evidentia_gen.k1 import K1Source, load_k1_policy
from evidentia_gen.k1_answers import export_k1_answers
from evidentia_gen.profiles import build_background, load_profile_policy
from evidentia_gen.seed_registry import SeedRegistry

DEFAULT_SPEC = Path(__file__).resolve().parents[2] / "docs" / "dac-ta" / "kich-ban.yaml"


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build profile background + K1 source, verify invariants, and seal external L3 answers."
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Explicit output directory outside the repository checkout for answers.json and answers.sha256.",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        required=True,
        help="Explicit SeedRegistry JSON file path outside the repository checkout.",
    )
    parser.add_argument(
        "--profile",
        choices=("demo", "full"),
        default="demo",
        help="World profile from specification (default: demo).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=31,
        help="Non-negative integer world seed (default: 31).",
    )
    parser.add_argument(
        "--seed-use",
        choices=("tuning", "report"),
        default="tuning",
        help="Seed role recorded in SeedRegistry and AnswerManifest (default: tuning).",
    )
    parser.add_argument(
        "--spec",
        type=Path,
        default=DEFAULT_SPEC,
        help="Path to scenario specification YAML.",
    )
    parser.add_argument(
        "--source-key",
        default="source/0",
        help="K1Source key identifier (default: source/0).",
    )
    return parser.parse_args(argv)


def _verify_world_invariants(ledger: Ledger, source: K1Source) -> int:
    if not ledger.verify_chain():
        raise RuntimeError("ledger chain verification failed")

    all_events = ledger.scan()
    if not all(ledger.cat.spec(event["type"])[0].family == "world" for event in all_events):
        raise RuntimeError("non-world event found in synthetic generator ledger")

    postings = ledger.scan(type_="PostingRecorded")
    net_posting = sum(
        event["payload"]["amount"] * (1 if event["payload"]["direction"] == "credit" else -1)
        for event in postings
    )
    if net_posting != 0:
        raise RuntimeError(f"posting double-entry sum mismatch: {net_posting}")

    resident_accounts = {resident.account for resident in source.world.residents}
    if any(
        event["payload"]["balance_after"] < 0
        for event in postings
        if event["payload"]["account_id"] in resident_accounts
    ):
        raise RuntimeError("negative resident account balance observed")

    snapshot = source.snapshot()
    if snapshot.pool_ref is None or source.groups.balance(snapshot.pool_ref) < 0:
        raise RuntimeError("invalid K1 source pool balance")

    return len(all_events)


def main(argv: Sequence[str] | None = None) -> int:
    """Run world generation, invariant verification, external answer sealing, and hash check."""
    args = _parse_args(argv)
    if args.seed < 0:
        raise ValueError(f"seed must be >= 0, got {args.seed}")
    if not isinstance(args.source_key, str) or not args.source_key.strip():
        raise ValueError("source-key must be a non-empty string")

    validate_output_dir(args.output)
    registry = SeedRegistry(args.registry)
    seed_use: SeedUse = args.seed_use

    bg_policy = load_profile_policy(args.spec, args.profile)
    k1_policy = load_k1_policy(args.spec)
    ledger = Ledger(
        ":memory:",
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=SimulatedClock(bg_policy.setup_start),
        seed=str(args.seed).encode(),
    )
    try:
        world = build_background(args.seed, ledger, specification=args.spec, profile=args.profile)
        source = K1Source(world, k1_policy, key=args.source_key)
        world.advance(world.policy.end)

        event_count = _verify_world_invariants(ledger, source)
        ref = export_k1_answers(
            source,
            args.output,
            seed_use=seed_use,
            seed_registry=registry,
            profile=args.profile,
        )
        verified = verify_sealed_answers(
            ref.manifest_path,
            ref.sha256,
            seal_path=ref.seal_path,
            ledger=ledger,
        )
        provenance = verified.metadata.get("provenance", {})
        if (
            verified.seed != args.seed
            or verified.seed_use != seed_use
            or verified.profile != args.profile
            or provenance.get("ledger_head") != ledger.head()
            or verified.ledger_head_hash != ledger.head()["hash"]
            or verified.sha256() != ref.sha256
        ):
            raise RuntimeError("sealed answer verification mismatch")

        summary = {
            "artifact_verified": True,
            "background_weeks": world.policy.background_weeks,
            "chain_verified": True,
            "invariants_verified": True,
            "ledger_event_count": event_count,
            "ledger_offset": ledger.head()["ledger_offset"],
            "manifest_path": str(ref.manifest_path),
            "population": world.policy.population,
            "profile": args.profile,
            "registry_path": str(registry.path),
            "scenario_weeks": world.policy.scenario_weeks,
            "seal_path": str(ref.seal_path),
            "seed": args.seed,
            "seed_use": seed_use,
            "sha256": ref.sha256,
        }
        print(json.dumps(summary, sort_keys=True))
    finally:
        ledger.db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
