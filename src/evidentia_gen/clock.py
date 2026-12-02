"""Đồng hồ đầu vào và lịch thực thi theo thời gian giả lập (10.S7, 12.C2)."""

import heapq
from collections.abc import Callable
from dataclasses import dataclass, field

from evidentia.canon import parse_time


def _time(value: str | int) -> int:
    if isinstance(value, str):
        return parse_time(value)
    if type(value) is not int:
        raise TypeError("time must be a UTC string or integer microseconds")
    return value


class SimulatedClock:
    def __init__(self, start: str | int):
        self._now = _time(start)

    def now_us(self) -> int:
        return self._now

    def advance_to(self, until: str | int) -> None:
        target = _time(until)
        if target < self._now:
            raise ValueError("simulated time cannot go backwards")
        self._now = target


@dataclass(order=True, frozen=True)
class _Scheduled:
    at: int
    key: str
    action: Callable[[], None] = field(compare=False)


class EventSchedule:
    """Mỗi action là một thao tác nguyên tử. Cùng thời điểm thì xếp theo key, không theo lần thêm."""

    def __init__(self, clock: SimulatedClock):
        self.clock = clock
        self._queue: list[_Scheduled] = []
        self._keys: set[str] = set()

    def schedule(self, at: str | int, key: str, action: Callable[[], None]) -> None:
        at = _time(at)
        if at < self.clock.now_us():
            raise ValueError("cannot schedule in the past")
        if not isinstance(key, str) or not key or key in self._keys:
            raise ValueError("schedule key must be non-empty and unique")
        if not callable(action):
            raise TypeError("action must be callable")
        heapq.heappush(self._queue, _Scheduled(at, key, action))
        self._keys.add(key)

    def advance(self, until: str | int) -> None:
        target = _time(until)
        if target < self.clock.now_us():
            raise ValueError("simulated time cannot go backwards")
        while self._queue and self._queue[0].at <= target:
            item = heapq.heappop(self._queue)
            self.clock.advance_to(item.at)
            try:
                item.action()
            except Exception:
                heapq.heappush(self._queue, item)
                raise
        self.clock.advance_to(target)
