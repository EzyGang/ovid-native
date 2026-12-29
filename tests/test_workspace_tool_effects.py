import importlib
import inspect
import pkgutil
from dataclasses import fields
from typing import Any, cast

from ovid_core.capabilities.base import BaseCapability
from ovid_core.tools import ToolEffect
from ovid_core.tools.base import BaseTool, BaseToolset

import ovid_native


READ_SAFE = ToolEffect(kind='read', replay='safe')
WRITE_UNSAFE = ToolEffect(kind='workspace_write', replay='unsafe')
COMMAND_UNSAFE = ToolEffect(kind='external', replay='unsafe')


def collect_native_subclasses[T](base: type[T]) -> set[type[T]]:
    found: set[type[T]] = set()
    for subclass in base.__subclasses__():
        found |= collect_native_subclasses(subclass)
        if subclass.__module__.startswith('ovid_native.') and not inspect.isabstract(subclass):
            found.add(subclass)

    return found


def test_every_concrete_native_tool_declares_its_effect_and_namespaced_ids() -> None:
    for module in pkgutil.walk_packages(ovid_native.__path__, 'ovid_native.'):
        importlib.import_module(module.name)

    tools = {(tool.id, tool.__name__, tool.effect) for tool in collect_native_subclasses(BaseTool)}
    toolsets = {toolset.id for toolset in collect_native_subclasses(BaseToolset) if 'id' in vars(toolset)}
    capabilities = {
        field.default
        for capability in collect_native_subclasses(BaseCapability)
        for field in fields(cast('Any', capability))
        if field.name == 'id'
    }

    assert tools == {
        ('ovid_native.search.glob', 'GlobTool', READ_SAFE),
        ('ovid_native.search.grep', 'GrepTool', READ_SAFE),
        ('ovid_native.fff.glob', 'FffGlobTool', READ_SAFE),
        ('ovid_native.fff.find_files', 'FffFindTool', READ_SAFE),
        ('ovid_native.fff.grep', 'FffGrepTool', READ_SAFE),
        ('ovid_native.fff.multi_grep', 'FffMultiGrepTool', READ_SAFE),
        ('ovid_native.ast.grep', 'AstGrepTool', READ_SAFE),
        ('ovid_native.ast.edit_preview', 'AstEditPreviewTool', READ_SAFE),
        ('ovid_native.files.write', 'WriteTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.replace', 'ReplaceEditTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.patch', 'PatchEditTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.apply_patch', 'ApplyPatchEditTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.hashline', 'HashlineEditTool', WRITE_UNSAFE),
        ('ovid_native.ast.edit_apply', 'AstEditApplyTool', WRITE_UNSAFE),
        ('ovid_native.images.view', 'ViewImageTool', READ_SAFE),
        ('ovid_native.shell.run', 'ShellTool', COMMAND_UNSAFE),
        ('ovid_native.shell_jobs.start', 'ShellStartTool', COMMAND_UNSAFE),
        ('ovid_native.shell_jobs.status', 'ShellStatusTool', READ_SAFE),
        ('ovid_native.shell_jobs.output', 'ShellOutputTool', READ_SAFE),
        ('ovid_native.shell_jobs.cancel', 'ShellCancelTool', ToolEffect(kind='external', replay='safe')),
    }
    # The shell tools take their approval from the capability.
    assert {tool.__name__ for tool in collect_native_subclasses(BaseTool) if tool.approval.required} == {
        'WriteTool',
        'ReplaceEditTool',
        'PatchEditTool',
        'ApplyPatchEditTool',
        'HashlineEditTool',
        'AstEditApplyTool',
    }
    assert toolsets == {
        'ovid_native.files.edit_mode',
        'ovid_native.search.source',
        'ovid_native.fff.source',
        'ovid_native.ast.source',
    }
    assert capabilities == {
        'ovid_native.files',
        'ovid_native.file_reads',
        'ovid_native.search',
        'ovid_native.fff',
        'ovid_native.ast',
        'ovid_native.images',
        'ovid_native.shell',
        'ovid_native.shell_jobs',
    }
