import importlib
import inspect
import pkgutil
from typing import Any

import ovid_native
from ovid_native.ast.models import AstRewriteOperation, AstRewritePreviewRequest, AstScanOptions
from ovid_native.files import EditMode, EditModeToolset
from ovid_native.workspace.evidence import WorkspaceSourcePresenter, capture_source_presentation
from ovid_native.workspace.service import NativeWorkspaceSession
from ovid_native.workspace.toolsets import WorkspaceSourceTool, WorkspaceSourceToolset


def collect_native_subclasses[T](base: type[T]) -> set[type[T]]:
    """Import all modules of the package, and return its concrete subclasses of `base`."""
    for module in pkgutil.walk_packages(ovid_native.__path__, 'ovid_native.'):
        importlib.import_module(module.name)

    found: set[type[T]] = set()
    pending = [base]
    while pending:
        subclasses = pending.pop().__subclasses__()
        pending.extend(subclasses)
        found.update(subclass for subclass in subclasses if not inspect.isabstract(subclass))
    return {subclass for subclass in found if subclass.__module__.startswith('ovid_native.')}


def create_edit_toolset(workspace: NativeWorkspaceSession) -> EditModeToolset[None]:
    return EditModeToolset[None](
        provider=workspace.files,
        state=workspace.edit_mode,
        workspace=workspace,
        mode_providers=(),
        tool_text={mode: {} for mode in EditMode},
    )


def create_presenter(workspace: NativeWorkspaceSession) -> WorkspaceSourcePresenter:
    """Build a presenter for the current edit mode of `workspace`."""
    selection = workspace.edit_mode.current
    return WorkspaceSourcePresenter(
        observations=workspace.observations,
        presentation=capture_source_presentation(selection.mode, selection.generation),
    )


def create_source_toolset[Provider](
    toolset: type[WorkspaceSourceToolset[Any, Provider]],
    workspace: NativeWorkspaceSession,
    provider: Provider,
    *tools: type[WorkspaceSourceTool[Any, Provider, Any, Any]],
) -> WorkspaceSourceToolset[None, Provider]:
    return toolset(
        provider=provider,
        state=workspace.edit_mode,
        observations=workspace.observations,
        tools={tool: {} for tool in tools},
    )


def build_rewrite(pattern: str, replacement: str, *paths: str, language: str | None = None) -> AstRewritePreviewRequest:
    return AstRewritePreviewRequest(
        operations=(AstRewriteOperation(pattern=pattern, replacement=replacement),),
        scan=AstScanOptions(paths=paths),
        language=language,
    )
