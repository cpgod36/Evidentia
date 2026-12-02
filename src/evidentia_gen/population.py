"""Cơ cấu nội bộ theo quyết định Cao ở issue #3, không phải API dựng thế giới.

Số cá nhân = tổng khách - shop - startup. Số trong bảng background đọc từ YAML;
các dây/nhóm chọn thành viên từ toàn bộ pool cá nhân, không tạo thêm người.
Layout chỉ cấp chỉ số nội bộ đã xáo theo seed, không ghi sổ hay trả vai/đáp án cho UI.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

from .seed import SeededIds


def _count(value: int, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class PopulationComposition:
    population: int
    shops: int
    startups: int
    declared_individuals: int = 0
    groups: tuple[tuple[str, int], ...] = ()
    version: int = 1

    def __post_init__(self):
        for name in ("population", "shops", "startups", "declared_individuals"):
            _count(getattr(self, name), name)
        if type(self.version) is not int or self.version != 1:
            raise ValueError("unsupported composition version")
        if self.individuals <= 0 or self.individuals < self.declared_individuals:
            raise ValueError("population cannot accommodate organizations and declared individuals")
        if not isinstance(self.groups, tuple):
            raise TypeError("group counts must be an immutable tuple")
        names = []
        for entry in self.groups:
            if not isinstance(entry, tuple) or len(entry) != 2:
                raise ValueError("invalid group entry")
            name, count = entry
            if not isinstance(name, str) or not name or name in names:
                raise ValueError("group names must be unique non-empty strings")
            _count(count, name)
            names.append(name)

    @property
    def individuals(self) -> int:
        return self.population - self.shops - self.startups


def load_population_composition(scenarios: str | Path, *, population: int) -> PopulationComposition:
    """Đọc số từ đặc tả được truyền rõ đường dẫn; không sao chép số hoặc sửa YAML."""
    source = yaml.safe_load(Path(scenarios).read_text(encoding="utf-8"))
    if not isinstance(source, dict) or type(source.get("version")) is not int or source["version"] != 1:
        raise ValueError("unsupported scenario specification")
    background = source.get("background")
    required = ("individuals", "L9_shop", "L6_startup")
    if not isinstance(background, dict) or any(key not in background for key in required):
        raise ValueError("scenario background must declare individuals, shops and startups")
    if any(not isinstance(name, str) or not name for name in background):
        raise ValueError("background names must be non-empty strings")
    return PopulationComposition(
        population=population, shops=background["L9_shop"], startups=background["L6_startup"],
        declared_individuals=background["individuals"],
        groups=tuple((name, background[name]) for name in sorted(background) if name not in required),
    )


class PopulationLayout:
    """Pool chỉ số riêng tư để bộ sinh ghép chủ thể và chọn thành viên từ người đã có."""

    def __init__(self, composition: PopulationComposition, ids: SeededIds):
        self.composition = composition
        self._ids = ids
        ranked = sorted(range(composition.population), key=lambda i: ids.ref("population-assignment", i))
        split = composition.individuals
        self.individuals = tuple(ranked[:split])
        self.shops = tuple(ranked[split:split + composition.shops])
        self.startups = tuple(ranked[split + composition.shops:])

    def select_members(self, count: int, namespace: str) -> tuple[int, ...]:
        """Mọi người (kể cả phần bù) cùng đủ điều kiện; các nhóm được phép chọn trùng."""
        if type(count) is not int or not 0 <= count <= len(self.individuals):
            raise ValueError("member count exceeds individual population")
        ranked = sorted(self.individuals, key=lambda i: self._ids.ref("population-members", namespace, i))
        return tuple(ranked[:count])
