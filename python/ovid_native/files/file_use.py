import json
from collections.abc import Collection, Iterable, Sequence
from contextlib import suppress

from ovid_core.messages import AgentMessage, ToolCallPart, ToolReturnPart
from ovid_core.models import BaseModel
from pydantic import JsonValue

from ovid_native.files.read_targets import parse_read_target, split_read_targets
from ovid_native.files.written_paths import list_written_paths
from ovid_native.workspace.errors import WorkspaceReadError


class FileUse(BaseModel):
    """The sorted paths that the tool calls of a conversation read and changed, and the URLs of other resources."""

    read_paths: tuple[str, ...] = ()
    changed_paths: tuple[str, ...] = ()
    resource_urls: tuple[str, ...] = ()

    def render(self) -> str:
        """Return one tagged list for each kind of use. A changed path is only in the list of the changed files."""
        changed = frozenset(self.changed_paths)
        read_only = tuple(path for path in self.read_paths if path not in changed)
        lists = (
            ('read-files', read_only),
            ('read-resources', self.resource_urls),
            ('modified-files', self.changed_paths),
        )
        return '\n\n'.join(f'<{tag}>\n{"\n".join(values)}\n</{tag}>' for tag, values in lists if values)


def collect_file_use(
    messages: Sequence[AgentMessage],
    *,
    read_tools: Collection[str] = frozenset({'read'}),
    change_tools: Collection[str] = frozenset({'write', 'edit', 'ast_edit_apply'}),
) -> FileUse:
    """List the files of the calls in `messages`. The tool names are the names that the model sees.

    A call without a result counts with the paths of its arguments, because it can have changed a file. A tool with
    another name counts when it reports `changed_paths` in its metadata. This includes a script that failed.
    """
    parts = [part for message in messages for part in message.parts]
    returns = {part.tool_call_id: part for part in parts if isinstance(part, ToolReturnPart)}
    read: set[str] = set()
    changed: set[str] = set()
    urls: set[str] = set()
    for call in parts:
        if not isinstance(call, ToolCallPart):
            continue
        returned = returns.get(call.tool_call_id)
        if returned is not None:
            changed.update(_list_reported_changes(returned.metadata))
            if returned.outcome != 'success':
                continue
        if call.tool_name in change_tools:
            changed.update(_list_changed_paths(call, returned))
        elif call.tool_name in read_tools:
            match None if returned is None else returned.metadata:
                case {'scheme': str() as scheme, 'url': str() as url} if scheme != 'file':
                    urls.add(url)
                case metadata:
                    read.update(_list_read_paths(call, metadata))

    return FileUse(
        read_paths=tuple(sorted(read)), changed_paths=tuple(sorted(changed)), resource_urls=tuple(sorted(urls))
    )


def _list_reported_changes(metadata: JsonValue) -> Iterable[str]:
    """Read the `changed_paths` of a result, and of each call that a `run_code` script made."""
    match metadata:
        case {'ovid_code_calls': list() as calls}:
            return [path for call in calls for path in _list_reported_changes(call)]
        case {'changed_paths': list() as paths}:
            return [path for path in paths if isinstance(path, str)]
        case _:
            return ()


def _list_changed_paths(call: ToolCallPart, returned: ToolReturnPart | None) -> Iterable[str]:
    match returned:
        case ToolReturnPart(metadata={'changes': list() as changes}):
            return [
                path
                for change in changes
                if isinstance(change, dict)
                for path in (change.get('path'), change.get('destination'))
                if isinstance(path, str)
            ]
        case ToolReturnPart(content={'result': {'files': list() as files}}):
            return [path for file in files if isinstance(file, dict) and isinstance(path := file.get('path'), str)]
        case _:
            return list_written_paths(_parse_arguments(call)) or ()


def _list_read_paths(call: ToolCallPart, metadata: JsonValue) -> Iterable[str]:
    match metadata:
        case {'scheme': 'file', 'resource': {'kind': 'multi', 'targets': list() as targets}}:
            return [
                path
                for target in targets
                if isinstance(target, dict)
                and target.get('status') == 'ok'
                and isinstance(path := target.get('path'), str)
            ]
        case {'scheme': 'file', 'resource': {'status': str() as status} as resource}:
            return [path] if status == 'ok' and isinstance(path := resource.get('path'), str) else ()
        case {'url': _} if metadata.get('scheme') != 'file':
            return ()

    argument = _parse_arguments(call).get('path')
    if isinstance(argument, str):
        with suppress(WorkspaceReadError):
            return [parse_read_target(target).path for target in split_read_targets(argument)]
    return ()


def _parse_arguments(call: ToolCallPart) -> dict[str, JsonValue]:
    arguments = call.arguments
    if isinstance(arguments, str):
        # A streamed call keeps its arguments as JSON text, and a text-input tool such as Hashline keeps its raw input.
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return {'input': arguments}
    return arguments if isinstance(arguments, dict) else {}
