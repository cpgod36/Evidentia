"""Cơ cấu đúng tổng, xáo vai nội bộ, các nhóm không tạo thêm người (10.S2, S3, S8)."""

from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evidentia_gen.population import PopulationComposition, PopulationLayout, load_population_composition
from evidentia_gen.seed import SeededIds


def test_S3_normative_background_counts_fill_total_without_hardcoded_remainder():
    spec = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"
    original = spec.read_bytes()
    composition = load_population_composition(spec, population=10000)
    assert (composition.individuals, composition.shops, composition.startups) == (9697, 300, 3)
    assert composition.individuals + composition.shops + composition.startups == composition.population
    assert composition.declared_individuals == 9000
    assert dict(composition.groups)["L1_hui_thuong"] == 20
    assert spec.read_bytes() == original


@given(st.integers(min_value=1, max_value=200), st.integers(min_value=0, max_value=50),
       st.integers(min_value=0, max_value=10), st.integers(min_value=0, max_value=2**32))
def test_S3_layout_partitions_every_customer_once_and_groups_select_only_individuals(people, shops, startups, seed):
    composition = PopulationComposition(people + shops + startups, shops, startups)
    ids = SeededIds(seed)
    layout = PopulationLayout(composition, ids)
    assert len(layout.individuals) == people
    assert len(layout.shops) == shops and len(layout.startups) == startups
    assert sorted(layout.individuals + layout.shops + layout.startups) == list(range(composition.population))
    assert set(layout.select_members(people, "group")) == set(layout.individuals)
    assert layout.select_members(min(people, 5), "group") == layout.select_members(min(people, 5), "group")
    assert layout.individuals == PopulationLayout(composition, SeededIds(seed)).individuals


def test_S8_roles_are_seeded_and_all_extra_people_remain_eligible_across_groups():
    composition = PopulationComposition(100, 2, 1, declared_individuals=90)
    first = PopulationLayout(composition, SeededIds(31))
    second = PopulationLayout(composition, SeededIds(32))
    assert first.individuals != second.individuals
    assert set(first.select_members(97, "group-a")) == set(first.individuals)
    assert set(first.select_members(97, "group-b")) == set(first.individuals)
    with pytest.raises(ValueError):
        first.select_members(98, "group")
    with pytest.raises(ValueError):
        first.select_members(True, "group")


def test_S3_loader_reads_changed_quantities_instead_of_copying_specification(tmp_path):
    spec = tmp_path / "scenarios.yaml"
    spec.write_text("version: 1\\nbackground:\\n  individuals: 10\\n  L9_shop: 4\\n  L6_startup: 2\\n  L1_hui: 8\\n".replace("\\n", "\n"),
                    encoding="utf-8")
    composition = load_population_composition(spec, population=30)
    assert (composition.individuals, composition.shops, composition.startups) == (24, 4, 2)
    assert composition.groups == (("L1_hui", 8),)


@pytest.mark.parametrize("change", [
    {"population": 0}, {"population": True}, {"shops": -1}, {"startups": 1.5},
    {"declared_individuals": 100}, {"groups": (("group", True),)},
    {"groups": (("group", 1), ("group", 2))}, {"version": True},
])
def test_S8_invalid_population_composition_is_rejected(change):
    with pytest.raises(ValueError):
        replace(PopulationComposition(20, 2, 1), **change)


def test_S8_population_groups_must_be_immutable():
    with pytest.raises(TypeError, match="immutable"):
        PopulationComposition(20, 2, 1, groups=[])
