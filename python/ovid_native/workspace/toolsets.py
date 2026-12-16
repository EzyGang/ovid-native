from abc import abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, ClassVar, TypedDict, Unpack

from ovid_core.artifacts import ArtifactStore
from ovid_core.models import BaseModel
from ovid_core.runtime.context import RunContext
from ovid_core.tools.base import BaseTool, BaseToolset, ToolExecutionContext
from ovid_core.tools.models import ToolEffect, ToolResult

from ovid_native.workspace.evidence import (
    EditableSourceGroup,
    WorkspaceSourcePresenter,
    build_observation_metadata,
    capture_source_presentation,
)
from ovid_native.workspace.observations import WorkspaceObservationService


if TYPE_CHECKING:
    from ovid_native.files.edit_modes import EditModeState


class ToolText(TypedDict, total=False):
    wire_name: str | None
    description: str | None


class WorkspaceTool[Deps, Args: BaseModel, Result: ToolResult](BaseTool[Deps, Args, Result]):
    def __init__(self, **text: Unpack[ToolText]) -> None:
        wire_name = text.get('wire_name')
        description = text.get('description')
        if wire_name is not None:
            self.presentation = self.presentation.model_copy(update={'wire_name': wire_name})
        if description is not None:
            self.description = description


class WorkspaceResultTool[Deps, Provider, Args: BaseModel, Result: ToolResult](WorkspaceTool[Deps, Args, Result]):
    def __init__(self, *, provider: Provider, **text: Unpack[ToolText]) -> None:
        super().__init__(**text)
        self._provider = provider

    async def execute(self, context: ToolExecutionContext[Deps], arguments: Args) -> Result:
        del context
        content = await self._build_content(arguments)
        return self.result_type(content=content.model_dump(mode='json'))

    @abstractmethod
    async def _build_content(self, arguments: Args) -> BaseModel: ...


class WorkspaceSourceTool[Deps, Provider, Args: BaseModel, Result: ToolResult](WorkspaceTool[Deps, Args, Result]):
    effect = ToolEffect(kind='read', replay='safe')
    artifact_hint: ClassVar[str] = ''

    def __init__(
        self,
        *,
        provider: Provider,
        presenter: WorkspaceSourcePresenter,
        artifacts: ArtifactStore | None = None,
        **text: Unpack[ToolText],
    ) -> None:
        super().__init__(**text)
        self._provider = provider
        self._presenter = presenter
        self._artifacts = artifacts
        if artifacts is not None and text.get('description') is None:
            self.description = f'{self.description} {self.artifact_hint}'

    async def _present_result[Data: BaseModel](
        self,
        context: ToolExecutionContext[Deps],
        result: Data,
        observe: Callable[[Data, WorkspaceSourcePresenter], Awaitable[tuple[EditableSourceGroup, ...]]],
        notices: Sequence[str],
    ) -> Result:
        structured = {'result': result.model_dump(mode='json')}
        if context.script_call:
            return self.result_type(content=structured)
        groups = await observe(result, self._presenter)
        observations = [
            build_observation_metadata(group.observation, [line.line_number for line in group.lines])
            for group in groups
            if group.editable and group.observation is not None
        ]
        if self._presenter.presentation.format == 'hashline':
            sections = [group.render(self._presenter.presentation) for group in groups]
            if notices:
                sections.append('\n'.join(notices))
            return self.result_type(
                content='\n\n'.join(sections),
                metadata={**structured, 'observations': observations},
            )
        return self.result_type(content=structured, metadata={'observations': observations})


class WorkspaceStepToolset[Deps](BaseToolset[Deps]):
    @abstractmethod
    async def prepare_for_step(self, context: RunContext[Deps]) -> BaseToolset[Deps]: ...

    async def get_tools(self, context: RunContext[Deps]) -> Sequence[BaseTool[Deps, Any, Any]]:
        return await (await self.prepare_for_step(context)).get_tools(context)


class WorkspaceSourceToolset[Deps, Provider](WorkspaceStepToolset[Deps]):
    def __init__(
        self,
        *,
        provider: Provider,
        state: EditModeState,
        observations: WorkspaceObservationService,
        tools: Mapping[type[WorkspaceSourceTool[Any, Provider, Any, Any]], ToolText],
        artifacts: ArtifactStore | None = None,
    ) -> None:
        self._provider = provider
        self._state = state
        self._observations = observations
        self._tools = tools
        self._artifacts = artifacts

    async def prepare_for_step(self, context: RunContext[Deps]) -> BaseToolset[Deps]:
        del context
        selection = self._state.current
        presenter = WorkspaceSourcePresenter(
            observations=self._observations,
            presentation=capture_source_presentation(selection.mode, selection.generation),
        )
        tools = [
            tool(provider=self._provider, presenter=presenter, artifacts=self._artifacts, **text)
            for tool, text in self._tools.items()
        ]
        return BoundWorkspaceToolset(owner=self, tools=tools)


class BoundWorkspaceToolset[Deps](BaseToolset[Deps]):
    def __init__(self, *, owner: BaseToolset[Deps], tools: Sequence[BaseTool[Deps, Any, Any]]) -> None:
        self.id = owner.id
        self._owner = owner
        self._tools = tuple(tools)

    async def prepare_for_step(self, context: RunContext[Deps]) -> BaseToolset[Deps]:
        return await self._owner.prepare_for_step(context)

    async def get_tools(self, context: RunContext[Deps]) -> Sequence[BaseTool[Deps, Any, Any]]:
        del context
        return self._tools


def build_file_page_notices(incomplete_reason: str | None, next_file_offset: int | None) -> list[str]:
    rows = [] if incomplete_reason is None else [f'Incomplete: {incomplete_reason}.']
    if next_file_offset is not None:
        rows.append(f'More files may match: continue with file_offset={next_file_offset}.')
    return rows
