from collections.abc import Sequence
from pathlib import Path

from ovid_native import _native
from ovid_native.discovery.errors import (
    FileDiscoveryCancelledError,
    FileDiscoveryConfigurationError,
    FileDiscoveryPathError,
    FileDiscoveryReadError,
)
from ovid_native.discovery.models import (
    NamedFileDiscoveryRequest,
    NamedFileDiscoveryResult,
    SkippedTextFile,
    TextFile,
    TextFileBatch,
)
from ovid_native.execution import NativeErrorTranslator, run_native_translated
from ovid_native.runtime import ensure_native_compatibility


_ERROR_TRANSLATOR = NativeErrorTranslator(
    {
        _native.NativeDiscoveryConfigurationError: FileDiscoveryConfigurationError,
        _native.NativeDiscoveryPathError: FileDiscoveryPathError,
        _native.NativeDiscoveryReadError: FileDiscoveryReadError,
        _native.NativeDiscoveryCancelledError: FileDiscoveryCancelledError,
    }
)


async def find_ancestor_entry(*, start: Path, name: str) -> Path | None:
    ensure_native_compatibility()
    value = await run_native_translated(
        lambda: _native.find_discovery_ancestor_entry(str(start), name),
        translator=_ERROR_TRANSLATOR,
    )
    return None if value is None else Path(value)


async def read_text_files(paths: Sequence[Path], *, max_bytes: int = 1_048_576) -> TextFileBatch:
    """Read each file that exists. A file that cannot be read, or that has more than `max_bytes`, becomes `skipped`."""
    ensure_native_compatibility()
    cancellation = _native.NativeDiscoveryCancellation()
    files, skipped = await run_native_translated(
        lambda: _native.read_discovery_text_files([str(path) for path in paths], max_bytes, cancellation),
        cancellation=cancellation,
        translator=_ERROR_TRANSLATOR,
    )
    return TextFileBatch(
        files=tuple(TextFile(path=Path(path), content=content) for path, content in files),
        skipped=tuple(SkippedTextFile(path=Path(path), reason=reason) for path, reason in skipped),
    )


async def discover_named_files(
    *,
    root: Path,
    request: NamedFileDiscoveryRequest,
) -> NamedFileDiscoveryResult:
    ensure_native_compatibility()
    cancellation = _native.NativeDiscoveryCancellation()
    paths, completion = await run_native_translated(
        lambda: _native.find_discovery_named_files(
            str(root),
            request.filename,
            list(request.exclude_directories),
            (request.max_depth, request.limit, request.timeout_seconds),
            cancellation,
        ),
        cancellation=cancellation,
        translator=_ERROR_TRANSLATOR,
    )
    return NamedFileDiscoveryResult(paths=tuple(paths), completion=completion)
