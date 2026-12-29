from ovid_native import _native
from ovid_native.execution import NativeErrorTranslator


class CommandError(Exception):
    pass


class CommandConfigurationError(CommandError):
    pass


class CommandPathError(CommandError):
    pass


class CommandExecutionError(CommandError):
    pass


class CommandCancelledError(CommandError):
    pass


class CommandClosedError(CommandError):
    pass


class CommandJobLimitError(CommandError):
    pass


class CommandJobNotFoundError(CommandError):
    pass


class CommandSyntaxError(CommandError):
    pass


class CommandParseLimitError(CommandError):
    pass


_ERROR_TRANSLATOR = NativeErrorTranslator(
    {
        _native.NativeCommandConfigurationError: CommandConfigurationError,
        _native.NativeCommandPathError: CommandPathError,
        _native.NativeCommandExecutionError: CommandExecutionError,
        _native.NativeCommandCancelledError: CommandCancelledError,
        _native.NativeCommandClosedError: CommandClosedError,
        _native.NativeCommandJobLimitError: CommandJobLimitError,
        _native.NativeCommandJobNotFoundError: CommandJobNotFoundError,
        _native.NativeCommandSyntaxError: CommandSyntaxError,
        _native.NativeCommandParseLimitError: CommandParseLimitError,
    }
)
