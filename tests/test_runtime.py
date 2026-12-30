import sys
import tomllib
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native import _native
from ovid_native.ast import get_ast_grep_version
from ovid_native.fff import get_fff_version
from ovid_native.runtime import NativeCompatibilityError, ensure_native_compatibility, get_runtime_info


def test_runtime_info_reports_native_build() -> None:
    info = get_runtime_info()

    assert info.api_version == 32
    assert info.operating_system in {'linux', 'macos', 'windows'}
    assert info.architecture


def test_native_import_keeps_the_gil_enabled() -> None:
    is_gil_enabled = getattr(sys, '_is_gil_enabled', lambda: True)

    assert _native.__name__ == 'ovid_native._native'
    assert is_gil_enabled()


def test_native_compatibility_rejects_a_mismatched_extension(mocker: MockerFixture) -> None:
    mocker.patch.object(_native, 'get_runtime_info', return_value=('macos', 'arm64', 999))

    with pytest.raises(NativeCompatibilityError, match='expects native API 32, found 999'):
        ensure_native_compatibility()


def test_embedded_engine_versions_equal_the_dependency_pins() -> None:
    manifest = tomllib.loads((Path(__file__).parents[1] / 'Cargo.toml').read_text())
    dependencies = manifest['dependencies']

    assert dependencies['fff-search']['version'] == f'={get_fff_version()}'
    assert dependencies['ast-grep-core'] == f'={get_ast_grep_version()}'
