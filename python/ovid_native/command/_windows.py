"""The commands in the arguments of the Windows shells."""

import re
from base64 import b64decode


WINDOWS_SHELLS = ('cmd', 'powershell', 'pwsh')
# PowerShell accepts each option also with only the start of its name.
_VALUE_OPTIONS = (
    'configurationname',
    'custompipename',
    'executionpolicy',
    'inputformat',
    'outputformat',
    'psconsolefile',
    'settingsfile',
    'version',
    'windowstyle',
    'workingdirectory',
)


def get_windows_payloads(program: str, arguments: tuple[str, ...]) -> tuple[str, ...]:
    """Return the text that a Windows shell runs. The second form has `/` for each `\\`, which quotes nothing there."""
    text = _get_cmd_text(arguments) if program == 'cmd' else _get_powershell_text(arguments)
    return tuple(dict.fromkeys((text, text.replace('\\', '/')))) if text else ()


def _get_cmd_text(arguments: tuple[str, ...]) -> str:
    for index, word in enumerate(arguments, start=1):
        # Git Bash needs `//c` for `/c`, and `/s/k` holds two options.
        found = re.fullmatch(r'(?://?(?:[adqsu]|[eftv]:\w+))*//?[ckr](.*)', word, re.IGNORECASE | re.DOTALL)
        if found is not None:
            return ' '.join((found[1], *arguments[index:])).strip()
    return ''


def _get_powershell_text(arguments: tuple[str, ...]) -> str:
    index = 0
    while index < len(arguments):
        word = arguments[index]
        name, index = word[1:].lower(), index + 1
        if not word.startswith('-'):
            return '' if word.lower().endswith('.ps1') else ' '.join(arguments[index - 1 :])
        if name == '' or 'file'.startswith(name):
            return ''
        if 'command'.startswith(name) or name in ('commandwithargs', 'cwa'):
            return ' '.join(arguments[index:])
        if name in ('e', 'ec') or (len(name) > 1 and 'encodedcommand'.startswith(name)):
            return _decode_command(arguments[index : index + 1])
        has_value = len(name) > 1 and any(option.startswith(name) for option in _VALUE_OPTIONS)
        index += has_value or name in ('ep', 'v', 'w', 'wd')
    return ''


def _decode_command(arguments: tuple[str, ...]) -> str:
    try:
        return b64decode(''.join(arguments), validate=True).decode('utf-16-le')
    except ValueError:
        # PowerShell rejects such a text too.
        return ''
