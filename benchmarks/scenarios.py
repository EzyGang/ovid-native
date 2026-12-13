import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from benchmarks.ast_scenarios import build_ast_benchmark_cases
from benchmarks.fff_scenarios import build_fff_benchmark_cases
from benchmarks.search_scenarios import build_search_benchmark_cases
from benchmarks.workspace_scenarios import build_workspace_benchmark_cases


type Measure = Callable[[int], float]
type AsyncMeasure = Callable[[Callable[[], Awaitable[object]]], Measure]
type BenchmarkCase = tuple[str, str, str, Measure, int, str]
type BenchmarkCases = tuple[tuple[BenchmarkCase, ...], Callable[[], None]]


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    operation: str
    purpose: str
    measure: Callable[[int], float]
    work_items: int
    work_unit: str


@dataclass(frozen=True, slots=True)
class ScenarioSuite:
    cases: tuple[Scenario, ...]
    close: Callable[[], None]


def build_scenarios(fixture_root: Path, work_root: Path) -> ScenarioSuite:
    loop = asyncio.new_event_loop()

    def build_async_measure(operation: Callable[[], Awaitable[object]]) -> Callable[[int], float]:
        def measure(loops: int) -> float:
            started = perf_counter()
            for _ in range(loops):
                loop.run_until_complete(operation())
            return perf_counter() - started

        return measure

    benchmark_cases = [
        Scenario(*case)
        for case in (
            *build_search_benchmark_cases(fixture_root, build_async_measure),
            *build_ast_benchmark_cases(fixture_root, work_root, loop, build_async_measure),
            *build_workspace_benchmark_cases(fixture_root, loop),
        )
    ]
    fff_cases, close = build_fff_benchmark_cases(fixture_root, loop, build_async_measure)
    benchmark_cases.extend(Scenario(*case) for case in fff_cases)

    return ScenarioSuite(cases=tuple(benchmark_cases), close=close)


def select_scenarios(all_scenarios: Sequence[Scenario], patterns: Sequence[str]) -> tuple[Scenario, ...]:
    if not patterns:
        return tuple(all_scenarios)

    selected = tuple(scenario for scenario in all_scenarios if any(pattern in scenario.name for pattern in patterns))
    if not selected:
        raise RuntimeError(f'No benchmark scenarios match: {", ".join(patterns)}')
    return selected
