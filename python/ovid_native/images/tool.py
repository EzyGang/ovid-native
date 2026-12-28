from base64 import b64encode
from typing import Unpack

from ovid_core.agents import OvidAgent
from ovid_core.errors import ToolExecutionError
from ovid_core.messages import BinaryContent, TextContent
from ovid_core.models import BaseModel
from ovid_core.runtime import DeferredRunResult
from ovid_core.tools import CallAccess, ToolEffect, ToolExecutionContext, ToolPresentation, ToolResult
from pydantic import Field

from ovid_native.files.byte_reads import WorkspaceBytesReadRequest
from ovid_native.workspace.access import describe_paths
from ovid_native.workspace.errors import WorkspaceError
from ovid_native.workspace.models import WorkspaceFilesProvider
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


try:
    from ovid_core.read.images import inspect_image
except ModuleNotFoundError as error:
    raise ModuleNotFoundError('The image tool requires the ovid-native[images] extra', name=error.name) from error


class ViewImageArguments(BaseModel):
    path: str = Field(min_length=1, description='Workspace path of a PNG, JPEG, GIF, or WebP image')
    question: str = Field(min_length=1, description='The question about the image')


class ViewImageTool[Deps](WorkspaceTool[Deps, ViewImageArguments, ToolResult]):
    id = 'ovid_native.images.view'
    description = (
        'Send an image file of the workspace and a question to a vision model, and get its text answer. '
        'You cannot read images yourself. Call this tool for each image path in the prompt.'
    )
    presentation = ToolPresentation(wire_name='view_image')
    args_type = ViewImageArguments
    result_type = ToolResult
    effect = ToolEffect(kind='read', replay='safe')
    scriptable = False

    def __init__(
        self,
        *,
        files: WorkspaceFilesProvider,
        agent: OvidAgent[None, str],
        model: str,
        max_bytes: int,
        **text: Unpack[ToolText],
    ) -> None:
        super().__init__(**text)
        self._files = files
        self._agent = agent
        self._model = model
        self._max_bytes = max_bytes

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: ViewImageArguments) -> CallAccess:
        del context
        return describe_paths((arguments.path,), 'read')

    async def execute(self, context: ToolExecutionContext[Deps], arguments: ViewImageArguments) -> ToolResult:
        del context
        try:
            file = await self._files.read_bytes(
                WorkspaceBytesReadRequest(path=arguments.path, max_bytes=self._max_bytes)
            )
        except WorkspaceError as error:
            raise ToolExecutionError(str(error)) from error
        image = inspect_image(file.data)
        if image is None:
            raise ToolExecutionError(f'{file.path} is not a PNG, JPEG, GIF, or WebP image')

        result = await self._agent.run(
            (
                TextContent(content=arguments.question),
                BinaryContent(data=b64encode(file.data), media_type=image.media_type),
            ),
            deps=None,
        )
        if isinstance(result, DeferredRunResult):
            raise ToolExecutionError('The vision model deferred tool calls and gave no answer')

        return ToolResult(
            content=result.output,
            metadata={'path': file.path, 'width': image.width, 'height': image.height, 'model': self._model},
        )
