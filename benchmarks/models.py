from collections.abc import Awaitable, Callable
from dataclasses import dataclass


type Measure = Callable[[int], float]
type AsyncMeasure = Callable[[Callable[[], Awaitable[object]]], Measure]


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    operation: str
    purpose: str
    measure: Measure
    work_items: int
    work_unit: str
