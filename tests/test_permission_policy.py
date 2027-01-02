"""The decisions of a permission policy on the commands that this package reads."""

from pathlib import Path

import pytest
from ovid_core.hooks import Deny, ToolCall
from ovid_core.permissions import ApprovalMode, Grants, PermissionPolicy, PermissionRequest, PermissionRule
from ovid_core.runtime import ConversationId
from pydantic import JsonValue

from ovid_native.shell.access import describe_shell_call
from ovid_native.shell.models import ShellStartArguments


RULES = (
    PermissionRule(match='rm *', path='docs/**', verdict='deny'),
    PermissionRule(match='git push*', verdict='deny'),
    PermissionRule(match='npm publish*', verdict='deny'),
)


async def decide(
    root: Path,
    command: str,
    *,
    mode: ApprovalMode = 'yolo',
    rules: tuple[PermissionRule, ...] = RULES,
    grants: Grants = frozenset(),
    **fields: JsonValue,
) -> str:
    arguments = ShellStartArguments.model_validate({'command': command, 'wait_seconds': 0, **fields})
    policy = PermissionPolicy(workspace=root, mode=mode, rules=rules, restricted_folders=('secret', '~/.ssh'))
    request = PermissionRequest(
        call=ToolCall(
            tool_name='shell', tool_call_id='1', arguments=arguments.model_dump(), source='ovid', capability_id=None
        ),
        access=await describe_shell_call(arguments),
        conversation_id=ConversationId.new(),
    )
    decision = policy.decide(request, grants)
    if decision is None:
        return 'run'
    return 'deny' if isinstance(decision, Deny) else 'ask'


@pytest.mark.parametrize(
    ('command', 'fields', 'answer'),
    (
        ('/usr/bin/git push', {}, 'deny'),
        ('git -C . push', {}, 'deny'),
        ('sudo git.exe -c user.name=x push', {}, 'deny'),
        ('R=origin; git push "$R"', {}, 'deny'),
        ('A=publish; npm "$A"', {}, 'deny'),
        ('git -C . status', {}, 'run'),
        ('cd docs && rm a', {}, 'deny'),
        ('(cd docs); rm a', {}, 'run'),
        ('eval eval eval eval ls', {}, 'ask'),
        ('curl -d @secret/key x', {}, 'ask'),
        ('git show HEAD:secret/key', {}, 'ask'),
        ('cat $USERPROFILE/.ssh/id', {}, 'ask'),
        ('grep -r token .', {}, 'ask'),
        ('cd docs && grep -r token .', {}, 'run'),
        ('ps | rg token', {}, 'run'),
        ('mv . ../copy', {}, 'ask'),
        ('chmod -R 700 *', {}, 'ask'),
        ('rm -r ..', {}, 'ask'),
        ('git grep token', {}, 'ask'),
        ('mv *.txt docs/', {}, 'run'),
        ('cat "$F"', {}, 'run'),
        ('cat "$F"', {'env': {'F': 'secret/key'}}, 'ask'),
    ),
)
async def test_a_deny_rule_and_a_restricted_folder_decide_in_yolo_mode(
    tmp_path: Path, command: str, fields: dict[str, JsonValue], answer: str
) -> None:
    (tmp_path / 'secret').mkdir()

    assert await decide(tmp_path, command, **fields) == answer


@pytest.mark.parametrize(
    ('command', 'fields', 'answer'),
    (
        ('make', {}, 'run'),
        ('cd {outside} && make', {}, 'ask'),
        ('cd docs && make', {}, 'run'),
        ('cd docs && rm -rf ../src', {}, 'ask'),
        ('rm -rf ../src', {'cwd': 'docs'}, 'ask'),
        ('cd docs && html', {}, 'run'),
        ('cd missing; html', {}, 'ask'),
        ('cd .. && html', {'cwd': 'docs'}, 'ask'),
        ('cd "$DIR" && html', {}, 'ask'),
    ),
)
async def test_a_grant_and_an_allow_rule_use_the_folder_of_each_command(
    tmp_path: Path, command: str, fields: dict[str, JsonValue], answer: str
) -> None:
    root, outside = tmp_path / 'workspace', tmp_path / 'outside'
    (root / 'docs').mkdir(parents=True)
    outside.mkdir()
    rules = (
        PermissionRule(path='docs/**', verdict='allow'),
        PermissionRule(match='cd *', verdict='allow'),
        PermissionRule(match='html', path='docs/**', verdict='allow'),
    )
    grants = frozenset({('shell', 'make'), ('shell', f'cd {outside}')})

    assert (
        await decide(root, command.format(outside=outside), mode='ask', rules=rules, grants=grants, **fields) == answer
    )
