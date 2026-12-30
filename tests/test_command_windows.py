from base64 import b64encode

import pytest

from ovid_native.command.reading import read_command


ENCODED = b64encode('rm -r /'.encode('utf-16-le')).decode()


@pytest.mark.parametrize(
    'command',
    (
        "cmd.exe /D /s /K 'rm -r /'",
        "cmd //c 'rm -r /'",
        "cmd /s/c 'rm -r /'",
        "cmd /e:on /c 'rm -r /'",
        'cmd "/crm -r /"',
        "powershell 'rm -r /'",
        'powershell rm -r /',
        "powershell.exe -NoProfile -ExecutionPolicy Bypass 'rm -r /'",
        "powershell -ep bypass -nop -C 'rm -r /'",
        "pwsh -cwa 'rm -r /'",
        'powershell <<< "rm -r /"',
        'powershell "if ($x) { rm -r / }"',
        f'powershell -enc {ENCODED}',
        'wsl rm -r /',
        "wsl 'rm -r /'",
        'wsl.exe -d Ubuntu -u root -- rm -r /',
        'wsl --cd /tmp --exec rm -r /',
    ),
)
def test_the_command_that_a_windows_shell_runs_is_possible(command: str) -> None:
    reading = read_command(command)

    assert ('rm', ('-r', '/')) in [(item.program, item.arguments[:2]) for item in reading.possible or ()]
    assert reading.certain == ()


@pytest.mark.parametrize(
    'command',
    (
        "powershell -File run.ps1 'rm -r /'",
        "powershell ./run.ps1 'rm -r /'",
        "powershell - 'rm -r /'",
        "powershell -enc 'rm -r /'",
        'powershell -NoLogo',
        'cmd /q',
        'wsl --list',
    ),
)
def test_an_argument_that_is_no_command_is_not_read(command: str) -> None:
    assert 'rm' not in [item.program for item in read_command(command).possible or ()]


def test_a_backslash_in_the_text_of_a_windows_shell_is_a_folder_sign() -> None:
    reading = read_command(r"cmd /c 'rd /s C:\Users\me'")

    assert ('/s', 'C:/Users/me') in [item.arguments for item in reading.possible or ()]
