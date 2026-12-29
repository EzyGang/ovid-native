import argparse
import atexit
import os
import shutil
import tempfile
from pathlib import Path

import pyperf

from benchmarks.fixtures import build_fixtures, validate_fixtures
from benchmarks.history import detect_environment, rebuild_index, sanitize_result, validate_recording
from benchmarks.scenarios import build_scenarios, select_scenarios


def main() -> None:
    parser = argparse.ArgumentParser(description='Run ovid-native public API benchmarks')
    parser.add_argument('--scenario', action='append', default=[], help='Scenario name substring to run')
    parser.add_argument('--fixture-root', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--record-version', help='Persist an immutable release benchmark record')
    parser.add_argument('--allow-dirty', action='store_true', help='Allow recording from a dirty worktree')
    parser.add_argument(
        '--release-extension', action='store_true', help='Assert the installed extension is release-built'
    )
    runner = pyperf.Runner(
        _argparser=parser,
        add_cmdline_args=_add_worker_arguments,
        program_args=('-m', 'benchmarks.run'),
    )
    args = runner.parse_args()

    profile = 'release' if args.release_extension else 'development'
    current = detect_environment(profile)
    destination = None
    pending = None
    if args.record_version and not args.worker:
        destination = validate_recording(args.record_version, current, allow_dirty=args.allow_dirty)
        pending = destination.with_name(f'.{destination.name}.{os.getpid()}.pending')
        if pending.exists():
            raise RuntimeError(f'Pending benchmark result already exists: {pending}')
        args.output = str(pending)

    fixture_root, work_root, fixture_digest = _prepare_workspace(args.fixture_root)
    args.fixture_root = fixture_root
    suite = build_scenarios(fixture_root, work_root)
    try:
        selected = select_scenarios(suite.cases, args.scenario)
        for scenario in selected:
            metadata = {
                **current.build_pyperf_metadata(fixture_digest),
                'ovid_operation': scenario.operation,
                'ovid_purpose': scenario.purpose,
                'ovid_work_items': scenario.work_items,
                'ovid_work_unit': scenario.work_unit,
            }
            runner.bench_time_func(scenario.name, scenario.measure, metadata=metadata)
    finally:
        suite.close()
    if destination is not None and pending is not None and not args.worker and pending.exists():
        sanitize_result(pending)
        if destination.exists():
            raise RuntimeError(f'Benchmark result already exists: {destination}')
        pending.rename(destination)
        rebuild_index()
        print(f'Recorded benchmark: {destination}')


def _add_worker_arguments(command: list[str], args: argparse.Namespace) -> None:
    for scenario in args.scenario:
        command.extend(('--scenario', scenario))
    command.extend(('--fixture-root', str(args.fixture_root)))
    if args.release_extension:
        command.append('--release-extension')


def _prepare_workspace(supplied_fixture_root: Path | None) -> tuple[Path, Path, str]:
    temporary_root = Path(tempfile.mkdtemp(prefix='ovid-native-benchmark-'))
    atexit.register(shutil.rmtree, temporary_root, True)
    work_root = temporary_root / 'work'
    work_root.mkdir()
    if supplied_fixture_root is None:
        fixture_root = temporary_root / 'fixtures'
        build_fixtures(fixture_root)
    else:
        fixture_root = supplied_fixture_root.resolve()
    return fixture_root, work_root, validate_fixtures(fixture_root)


if __name__ == '__main__':
    main()
