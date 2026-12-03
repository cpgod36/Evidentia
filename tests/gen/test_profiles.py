"""Cỡ thế giới đọc từ đặc tả, không co các ca; không dùng thuật toán lõi."""

from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import load_background_policy
from evidentia_gen.profiles import build_background, load_profile_policy, load_world_configuration

SPEC = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"


def test_T18_profile_dimensions_and_every_background_count():
    before = SPEC.read_bytes()
    demo = load_world_configuration(SPEC)
    full = load_world_configuration(SPEC, "full")
    assert (demo.population, demo.background_weeks, demo.scenario_weeks) == (1000, 8, 12)
    assert (full.population, full.background_weeks, full.scenario_weeks) == (10000, 8, 24)
    assert (demo.composition.individuals, demo.composition.shops, demo.composition.startups) == (969, 30, 1)
    assert dict(demo.composition.groups) == {
        "L1_hui_thuong": 2, "L2_hui_bo_tham": 1, "L5_hui_nhieu_day": 1, "L7_quy_nhom": 3, "L8_tu_thien": 1,
    }
    assert SPEC.read_bytes() == before


def test_T18_demo_world_has_exact_customer_count_and_full_twenty_week_horizon():
    policy = load_profile_policy(SPEC)
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
    try:
        world = build_background(31, ledger, specification=SPEC)
        assert len(world._fund_background._funds) == 3
        with ledger.group():
            world.advance(policy.end)
        assert len(world.residents) == 1000
        assert len(ledger.scan(type_="AccountOpened")) == 1001  # thêm clearing, không phải khách
        assert len(ledger.scan(type_="MerchantOnboarded")) == 30
        assert len(ledger.scan(type_="BusinessProfileDeclared")) == 31
        assert clock.now_us() == policy.end
        assert ledger.verify_chain()
        assert all(world._fund_background.ops.balance(f.pool) == 0 for f in world._fund_background._funds)
    finally:
        ledger.db.close()


def test_T21_profile_repeat_bytes_and_different_profiles_differ(tmp_path, monkeypatch):
    source = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    source["profiles"]["full"]["population"] = 60
    source["profiles"]["demo"]["population"] = 20
    source["background"].update(individuals=50, L9_shop=7, L6_startup=3)
    spec = tmp_path / "spec.yaml"
    spec.write_text(yaml.safe_dump(source), encoding="utf-8")
    full_policy = replace(load_background_policy(), population=60)
    monkeypatch.setattr("evidentia_gen.profiles.load_background_policy", lambda: full_policy)
    heads = []
    for name in ("demo", "full"):
        for tag in ("a", "b"):
            config = load_world_configuration(spec, name)
            policy = load_profile_policy(spec, name)
            clock = SimulatedClock(policy.setup_start)
            path = tmp_path / f"{name}-{tag}"
            ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
            try:
                world = build_background(31, ledger, specification=spec, profile=name)
                with ledger.group():
                    world.advance(policy.end)
                heads.append(ledger.head())
                assert len(world.residents) == config.population
                if name == "demo":
                    assert (config.composition.shops, config.composition.startups) == (2, 1)
                    assert dict(config.composition.groups)["L1_hui_thuong"] == 6
            finally:
                ledger.db.close()
        assert (tmp_path / f"{name}-a").read_bytes() == (tmp_path / f"{name}-b").read_bytes()
        assert (tmp_path / f"{name}-a.keys").read_bytes() == (tmp_path / f"{name}-b.keys").read_bytes()
    assert heads[0] == heads[1] and heads[2] == heads[3] and heads[0] != heads[2]


def test_T18_background_yaml_drift_is_rejected(monkeypatch):
    policy = replace(load_background_policy(), population=9999)
    monkeypatch.setattr("evidentia_gen.profiles.load_background_policy", lambda: policy)
    with pytest.raises(ValueError, match="differ"):
        load_profile_policy(SPEC)


def test_T18_profile_can_disable_funds_and_rejects_invalid_switch():
    policy = load_profile_policy(SPEC)
    ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=b"31")
    try:
        with pytest.raises(ValueError, match="include_funds"):
            build_background(31, ledger, specification=SPEC, include_funds=1)
        assert ledger.head()["ledger_offset"] == 0
        world = build_background(31, ledger, specification=SPEC, include_funds=False)
        assert not hasattr(world, "_fund_background")
    finally:
        ledger.db.close()


@given(population=st.integers(100, 10000))
@settings(max_examples=12, deadline=None)
def test_S9_scaling_reads_ratio_and_preserves_scenarios(population):
    import tempfile

    source = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    source["profiles"]["demo"]["population"] = population
    with tempfile.TemporaryDirectory() as folder:
        spec = Path(folder) / "spec.yaml"
        spec.write_text(yaml.safe_dump(source), encoding="utf-8")
        original = spec.read_bytes()
        result = load_world_configuration(spec)
        counts = dict(result.composition.groups)
        counts.update(L9_shop=result.composition.shops, L6_startup=result.composition.startups,
                      individuals=result.composition.declared_individuals)
        assert counts == {k: max(1, v * population // source["profiles"]["full"]["population"])
                          for k, v in source["background"].items()}
        assert result.composition.individuals + result.composition.shops + result.composition.startups == population
        assert spec.read_bytes() == original


@pytest.mark.parametrize("profile", ["", "small", None, True])
def test_T18_unknown_profile_rejected(profile):
    with pytest.raises(ValueError, match="profile"):
        load_world_configuration(SPEC, profile)
