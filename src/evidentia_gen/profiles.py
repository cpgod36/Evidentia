"""Cỡ thế giới theo 10.S9; chỉ dựng nền, chưa thay hợp đồng Generator/kịch bản."""

from dataclasses import dataclass, replace
from pathlib import Path

import yaml

from .background import BackgroundPopulation, load_background_policy
from .commerce import load_commerce_policy
from .funds import FundBackground, load_fund_policy
from .population import PopulationComposition


@dataclass(frozen=True)
class WorldConfiguration:
    name: str
    population: int
    background_weeks: int
    scenario_weeks: int
    composition: PopulationComposition


def load_world_configuration(specification: str | Path, profile: str = "demo") -> WorldConfiguration:
    source = yaml.safe_load(Path(specification).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    if type(profile) is not str or profile not in ("full", "demo"):
        raise ValueError("profile must be full or demo")
    profiles = source.get("profiles")
    if not isinstance(profiles, dict):
        raise TypeError("specification must declare profiles mapping")
    fields = ("population", "background_weeks", "scenario_weeks")
    for name in ("full", "demo"):
        row = profiles.get(name)
        if not isinstance(row, dict) or set(row) != set(fields):
            raise ValueError("profile must declare exactly the world dimensions")
        if any(type(row[key]) is not int or row[key] <= 0 for key in fields):
            raise ValueError("profile dimensions must be positive integers")
    full, selected = profiles["full"], profiles[profile]
    if profiles["demo"]["population"] > full["population"]:
        raise ValueError("demo population cannot exceed full")
    background = source.get("background")
    if not isinstance(background, dict) or not {"individuals", "L9_shop", "L6_startup"} <= background.keys():
        raise ValueError("missing background composition")
    if any(not isinstance(k, str) or not k or type(v) is not int or v < 0 for k, v in background.items()):
        raise ValueError("background counts must be non-negative integers")
    counts = {key: (value if profile == "full" else max(1, value * selected["population"] // full["population"]))
              for key, value in background.items()}
    composition = PopulationComposition(
        selected["population"], counts["L9_shop"], counts["L6_startup"], counts["individuals"],
        tuple((k, counts[k]) for k in sorted(counts) if k not in ("individuals", "L9_shop", "L6_startup")),
    )
    return WorldConfiguration(profile, **selected, composition=composition)


def load_profile_policy(specification: str | Path, profile: str = "demo"):
    configuration = load_world_configuration(specification, profile)
    full = load_world_configuration(specification, "full")
    policy = load_background_policy()
    fields = ("population", "background_weeks", "scenario_weeks")
    if any(getattr(policy, name) != getattr(full, name) for name in fields):
        raise ValueError("background.yaml dimensions differ from the full profile in specification")
    return replace(policy, **{name: getattr(configuration, name) for name in fields})


def build_background(seed, ledger, *, specification: str | Path, profile: str = "demo",
                     include_funds: bool = True) -> BackgroundPopulation:
    """Tạo nguồn ở setup_start; caller tiến đồng hồ bằng advance. Không dựng ca giả."""
    if type(include_funds) is not bool:
        raise ValueError("include_funds must be boolean")
    configuration = load_world_configuration(specification, profile)
    policy = load_profile_policy(specification, profile)
    world = BackgroundPopulation(seed, ledger, policy, composition=configuration.composition,
                                 commerce=load_commerce_policy())
    if include_funds:
        FundBackground(world, load_fund_policy())
    return world
