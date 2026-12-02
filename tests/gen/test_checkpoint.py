"""Khôi phục nguồn thật tại mốc nền; không dùng pickle hoặc sửa dữ liệu sổ."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, load_background_policy
from evidentia_gen.checkpoint import file_sha256, resume_background, save_checkpoint
from evidentia_gen.profiles import build_background, load_profile_policy

SPEC = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"


@pytest.fixture
def spec(tmp_path, monkeypatch):
    data = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    data["profiles"]["full"]["population"] = data["profiles"]["demo"]["population"] = 12
    data["background"].update(individuals=9, L9_shop=2, L6_startup=1, L7_quy_nhom=1)
    path = tmp_path / "spec.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    policy = replace(load_background_policy(), population=12)
    monkeypatch.setattr("evidentia_gen.profiles.load_background_policy", lambda: policy)
    return path


def create(path, spec, include_funds=True):
    policy = load_profile_policy(spec)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=b"31")
    return build_background(31, ledger, specification=spec, include_funds=include_funds)


@pytest.mark.parametrize("include_funds", [False, True])
def test_S8_resume_daily_matches_uninterrupted_bytes(spec, tmp_path, include_funds):
    heads = []
    for tag in ("direct", "resumed"):
        database = tmp_path / tag
        world = create(database, spec, include_funds)
        with world.ops.writer.ledger.group():
            world.advance(world.policy.scenario_start - 1)
        if tag == "resumed":
            state = tmp_path / "checkpoint.json"
            digest = save_checkpoint(world, state, specification=spec)
            head = world.ops.writer.ledger.head()
            world.ops.writer.ledger.db.close()
            world = resume_background(database, state, expected_sha256=digest, specification=spec)
            assert world.ops.writer.ledger.head() == head
            while world.schedule.clock.now_us() < world.policy.end - 1:
                world.advance(min(world.schedule.clock.now_us() + DAY, world.policy.end - 1))
        else:
            world.advance(world.policy.end - 1)
        heads.append(world.ops.writer.ledger.head())
        assert world.ops.writer.ledger.verify_chain()
        world.ops.writer.ledger.db.close()
    assert heads[0] == heads[1]
    assert (tmp_path / "direct").read_bytes() == (tmp_path / "resumed").read_bytes()
    assert (tmp_path / "direct.keys").read_bytes() == (tmp_path / "resumed.keys").read_bytes()


def test_S4_checkpoint_boundary_and_existing_file_preserved(spec, tmp_path):
    world = create(tmp_path / "world", spec)
    try:
        state = tmp_path / "state.json"
        with pytest.raises(ValueError, match="end of background"):
            save_checkpoint(world, state, specification=spec)
        assert not state.exists()
        with world.ops.writer.ledger.group():
            world.advance(world.policy.scenario_start - 1)
            with pytest.raises(ValueError, match="committed"):
                save_checkpoint(world, state, specification=spec)
        digest = save_checkpoint(world, state, specification=spec)
        with pytest.raises(FileExistsError):
            save_checkpoint(world, state, specification=spec)
        assert file_sha256(state) == digest
    finally:
        world.ops.writer.ledger.db.close()


def test_S4_corrupt_state_and_newer_ledger_rejected(spec, tmp_path):
    database, state = tmp_path / "world", tmp_path / "state.json"
    world = create(database, spec)
    try:
        world.advance(world.policy.scenario_start - 1)
        digest = save_checkpoint(world, state, specification=spec)
        raw = state.read_bytes()
        state.write_bytes(raw + b" ")
        with pytest.raises(ValueError, match="checksum"):
            resume_background(database, state, expected_sha256=digest, specification=spec)
        state.write_bytes(raw)
        world.advance(world.policy.scenario_start + DAY)
    finally:
        world.ops.writer.ledger.db.close()
    with pytest.raises(ValueError, match="head or chain"):
        resume_background(database, state, expected_sha256=digest, specification=spec)


def test_S4_wrong_sources_and_monetary_cache_rejected(spec, tmp_path):
    database, state = tmp_path / "world", tmp_path / "state.json"
    world = create(database, spec)
    world.advance(world.policy.scenario_start - 1)
    save_checkpoint(world, state, specification=spec)
    world.ops.writer.ledger.db.close()
    data = json.loads(state.read_text(encoding="utf-8"))
    original = data["sources"]
    data["sources"] = {}
    state.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="source or specification"):
        resume_background(database, state, expected_sha256=file_sha256(state), specification=spec)
    data["sources"] = original
    next(iter(data["accounts"].values()))["balance"] += 1
    state.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="monetary state"):
        resume_background(database, state, expected_sha256=file_sha256(state), specification=spec)
