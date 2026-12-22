import sys

import pytest
from pytest_mock import MockerFixture

from ovid_native import _native
from ovid_native.runtime import NativeCompatibilityError, ensure_native_compatibility, get_runtime_info


def test_runtime_info_reports_native_build() -> None:
    info = get_runtime_info()

    assert info.api_version == 25
    assert info.operating_system in {'linux', 'macos', 'windows'}
    assert info.architecture


def test_native_import_keeps_the_gil_enabled() -> None:
    is_gil_enabled = getattr(sys, '_is_gil_enabled', lambda: True)

    assert _native.__name__ == 'ovid_native._native'
    assert is_gil_enabled()


def test_native_compatibility_rejects_a_mismatched_extension(mocker: MockerFixture) -> None:
    mocker.patch.object(_native, 'get_runtime_info', return_value=('macos', 'arm64', 999))

    with pytest.raises(NativeCompatibilityError, match='expects native API 25, found 999'):
        ensure_native_compatibility()
