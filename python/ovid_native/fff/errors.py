from ovid_native import _native
from ovid_native.execution import NativeErrorTranslator


class FffError(Exception):
    pass


class FffConfigurationError(FffError):
    pass


class FffPathError(FffError):
    pass


class FffQueryError(FffError):
    pass


class FffPatternError(FffError):
    pass


class FffLimitError(FffError):
    pass


class FffIndexNotReadyError(FffError):
    pass


class FffClosedError(FffError):
    pass


class FffCancelledError(FffError):
    pass


class FffRuntimeError(FffError):
    pass


class FffStartupError(FffRuntimeError):
    pass


_ERROR_TRANSLATOR = NativeErrorTranslator(
    {
        _native.NativeFffConfigurationError: FffConfigurationError,
        _native.NativeFffPathError: FffPathError,
        _native.NativeFffQueryError: FffQueryError,
        _native.NativeFffPatternError: FffPatternError,
        _native.NativeFffLimitError: FffLimitError,
        _native.NativeFffIndexNotReadyError: FffIndexNotReadyError,
        _native.NativeFffClosedError: FffClosedError,
        _native.NativeFffCancelledError: FffCancelledError,
        _native.NativeFffRuntimeError: FffRuntimeError,
        _native.NativeFffStartupError: FffStartupError,
    }
)
