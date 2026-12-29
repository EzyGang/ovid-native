from ovid_native import _native
from ovid_native.execution import NativeErrorTranslator


class WorkspaceError(Exception):
    pass


class WorkspaceConfigurationError(WorkspaceError):
    pass


class WorkspacePathError(WorkspaceError):
    pass


class WorkspaceOperationUnavailableError(WorkspaceError):
    pass


class WorkspaceClosedError(WorkspaceError):
    pass


class WorkspaceReadError(WorkspaceError):
    pass


class WorkspaceEncodingError(WorkspaceReadError):
    pass


class WorkspaceBinaryFileError(WorkspaceReadError):
    pass


class WorkspaceLimitError(WorkspaceError):
    pass


class WorkspaceObservationError(WorkspaceError):
    pass


class WorkspaceObservationNotFoundError(WorkspaceObservationError):
    pass


class WorkspaceObservationCollisionError(WorkspaceObservationError):
    pass


class WorkspaceUnseenLineError(WorkspaceObservationError):
    pass


class WorkspaceObservedLineChangedError(WorkspaceObservationError):
    pass


class WorkspaceHashlineRejectedError(WorkspaceObservationError):
    def __init__(self, message: str, *, path: str, tag: str, rows: tuple[tuple[int, str, str], ...]) -> None:
        lines = [message, f'Current rows of {path}#{tag}:']
        previous = 0
        for number, short_hash, text in rows:
            if previous and number > previous + 1:
                lines.append('…')
            lines.append(f'{number}:{short_hash}|{text}')
            previous = number
        lines.append('Send the edit again with this tag. Do not read the file again.')
        super().__init__('\n'.join(lines))
        self.path = path
        self.tag = tag
        self.rows = rows


class WorkspaceStaleError(WorkspaceError):
    pass


class WorkspaceEditModeError(WorkspaceError):
    pass


class WorkspacePatchError(WorkspaceError):
    pass


class WorkspaceWriteError(WorkspaceError):
    pass


class WorkspacePartialCommitError(WorkspaceError):
    def __init__(self, *, landed: tuple[str, ...], pending: tuple[str, ...]) -> None:
        super().__init__(
            'Workspace patch committed only part of its operations. '
            f'Changed: {", ".join(landed) or "none"}. Pending: {", ".join(pending) or "none"}.'
        )
        self.landed = landed
        self.pending = pending


class _WorkspaceErrorTranslator(NativeErrorTranslator[WorkspaceError]):
    def __call__(self, error: Exception) -> WorkspaceError:
        if isinstance(error, _native.NativeWorkspacePartialCommitError):
            _, landed, pending, _ = error.args
            return WorkspacePartialCommitError(landed=tuple(landed), pending=tuple(pending))
        if isinstance(error, _native.NativeWorkspaceHashlineRejectedError):
            message, path, tag, rows = error.args
            return WorkspaceHashlineRejectedError(message, path=path, tag=tag, rows=tuple(rows))
        return super().__call__(error)


_ERROR_TRANSLATOR = _WorkspaceErrorTranslator(
    {
        _native.NativeWorkspaceReadError: WorkspaceReadError,
        _native.NativeWorkspaceEncodingError: WorkspaceEncodingError,
        _native.NativeWorkspaceBinaryFileError: WorkspaceBinaryFileError,
        _native.NativeWorkspaceLimitError: WorkspaceLimitError,
        _native.NativeWorkspaceObservationNotFoundError: WorkspaceObservationNotFoundError,
        _native.NativeWorkspaceObservationCollisionError: WorkspaceObservationCollisionError,
        _native.NativeWorkspaceUnseenLineError: WorkspaceUnseenLineError,
        _native.NativeWorkspaceObservedLineChangedError: WorkspaceObservedLineChangedError,
        _native.NativeWorkspaceStaleError: WorkspaceStaleError,
        _native.NativeWorkspaceEditModeError: WorkspaceEditModeError,
        _native.NativeWorkspacePatchError: WorkspacePatchError,
        _native.NativeWorkspacePartialCommitError: WorkspacePartialCommitError,
        _native.NativeWorkspaceHashlineRejectedError: WorkspaceHashlineRejectedError,
        _native.NativeWorkspaceWriteError: WorkspaceWriteError,
        _native.NativeWorkspacePathError: WorkspacePathError,
        _native.NativeWorkspaceClosedError: WorkspaceClosedError,
    }
)


def translate_native_workspace_error(error: Exception) -> WorkspaceError:
    return _ERROR_TRANSLATOR(error)
