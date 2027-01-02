<h1 align="center">Ovid Native</h1>

<p align="center">
  Workspace tools for AI agents, written in Rust for Python.
</p>

<p align="center">
  <a href="https://pypi.org/project/ovid-native/"><img src="https://img.shields.io/pypi/v/ovid-native" alt="Version on PyPI"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.14%2B-blue" alt="Python 3.14 or newer"></a>
  <a href="https://github.com/EzyGang/ovid-native/actions/workflows/ci.yml"><img src="https://github.com/EzyGang/ovid-native/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://github.com/EzyGang/ovid-native/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

Ovid Native gives an AI agent the tools to work in a folder: read and edit files, search code, run commands, and undo changes.
The operations are written in Rust, and the package has a typed Python API.

You can use it in two ways:

- Add the tools to an agent of [Ovid Core](https://github.com/EzyGang/ovid-core).
- Call the engines directly from your Python code, without an agent.

Installing the package gives no tool to an agent. Your application enables each one.

**[Documentation](https://ovid.ezygang.digital/core/native/)** · **[Build a coding agent](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/build-a-coding-agent.md)** · **[Releases](https://github.com/EzyGang/ovid-native/releases)**

## Installation

Ovid Native needs Python 3.14 or newer. It installs Ovid Core as a dependency.

```bash
uv add ovid-native
```

With pip, use `pip install ovid-native`.

Each wheel contains all operations.
Only the image tool needs an extra, `ovid-native[images]`. The extra `ovid-native[all]` includes it.
The [install guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/index.md#install-a-capability-profile) describes the other profile names.

| System | Wheels |
| --- | --- |
| Linux, manylinux | x86-64 and ARM64 |
| macOS | x86-64 and ARM64 |
| Windows | x86-64 |

On another system, the installer builds the package from the source distribution. This needs Rust 1.97 or newer and a C compiler.

## Quick start

### Search a folder

This program needs no model and no API key. It lists the Python files of the current folder and searches them:

```python
import asyncio
from pathlib import Path

from ovid_native.search import GlobRequest, GrepRequest, SearchEngine, SearchScanOptions


async def main() -> None:
    search = SearchEngine(root=Path.cwd())

    files = await search.glob(GlobRequest(patterns=('**/*.py',), file_type='file', limit=20))
    for match in files.matches:
        print(match.path)

    found = await search.grep(GrepRequest(pattern=r'def \w+', scan=SearchScanOptions(paths=('**/*.py',))))
    for file in found.files:
        for line in file.matches:
            print(f'{file.path}:{line.range.start.line}: {line.line_text.strip()}')


asyncio.run(main())
```

### Ask an agent about a folder

This program gives an agent tools to read and search the current folder. The agent cannot change a file.
Set the API key of your model provider first, for example `OPENAI_API_KEY`.

```python
import asyncio
from pathlib import Path

from ovid_core import AgentDefinition, AgentFactory
from ovid_core.config import ModelConfig, OvidConfig
from ovid_core.read import ReadCapability
from ovid_core.routing import ModelRef
from ovid_core.runtime import RunResult
from ovid_core.services import AgentServices
from ovid_native.files import WorkspaceFileReadsCapability
from ovid_native.search import SearchCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


async def main() -> None:
    config = OvidConfig(models={'primary': ModelConfig(provider='openai', model='gpt-6.1-sol')})
    async with NativeWorkspaceSession(root=Path.cwd()) as workspace:
        agent = await AgentFactory(config=config).build(
            AgentDefinition[None, str](
                model=ModelRef(name='primary'),
                deps_type=type(None),
                output_type=str,
                services=AgentServices((create_workspace_binding(workspace),)),
                capabilities=(
                    ReadCapability(),
                    WorkspaceFileReadsCapability(only_workspace=True),
                    SearchCapability(),
                ),
            )
        )
        result = await agent.run('What does this project do?', deps=None)

    # A run that waits for an approval returns a DeferredRunResult.
    assert isinstance(result, RunResult)
    print(result.output)


asyncio.run(main())
```

The files that the agent reads go to your model provider.
To let the agent change files and run commands after an approval, follow [Build a coding agent](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/build-a-coding-agent.md).

## Features

| Feature | Guide |
| --- | --- |
| Read, write, edit and patch files. An edit fails when its lines changed after the read. An interrupted edit can be rolled back. | [Files](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/files.md) |
| Find files and search text with literals, Rust regex or PCRE2 | [Search](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/search.md) |
| A warm index for repeated and fuzzy searches, and path completion for an input field | [FFF search](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/fff.md) |
| Search and rewrite code by its structure, with a preview | [AST](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/ast.md) |
| Run commands in an embedded Bash-compatible shell, with limits, background jobs, pseudoterminals and process cleanup | [Commands](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/command.md) |
| Shell tools for a model, with approvals and removed API keys | [Shell tools](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/shell.md) |
| Read what a command text runs, for your own permission rule | [Read a command](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/shell.md#read-a-command-for-your-own-rule) |
| Undo the changes of a prompt with snapshots in a separate Git repository | [Snapshots](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/snapshots.md) |
| Load `AGENTS.md` files and Git facts, also in a folder that nobody trusts | [Project rules](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/project.md) |
| Find files and programs without a workspace | [Discovery](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/discovery.md) |
| Let a model without image input ask about an image | [Images](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/images.md) |

### Tools of an agent

Add only the capabilities that the agent needs:

| Capability | Agent tools |
| --- | --- |
| `WorkspaceFilesCapability` | `write`, `edit`, and workspace files in the `read` tool |
| `WorkspaceFileReadsCapability` | Workspace files in the `read` tool, and no tool that writes |
| `SearchCapability` | `glob` and `grep` |
| `FffCapability` | `find_files`, `grep`, `multi_grep`, and optional `glob` |
| `AstCapability` | `ast_grep`, `ast_edit_preview` and `ast_edit_apply` |
| `ShellCapability` | `shell` |
| `ShellJobsCapability` | `shell_start`, `shell_status`, `shell_output` and `shell_cancel` |
| `ViewImageCapability` | `view_image` |

The `read` tool comes from `ReadCapability` of Ovid Core.
The tools that write files or run commands ask for an approval by default.
The model loads the tools of `FffCapability` and `AstCapability` only when it needs them.
[Add native tools to an agent](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/index.md#add-native-tools-to-an-agent) describes the IDs, the names, the configuration and the deferred tools.

### Examples

- [`examples/coding_agent`](https://github.com/EzyGang/ovid-native/tree/main/examples/coding_agent) is a complete coding agent with approvals, undo, a background agent, a SQLite store and a stdio server.
- [`examples/document_assistant`](https://github.com/EzyGang/ovid-native/tree/main/examples/document_assistant) answers questions about a folder of documents over HTTP, with the sources of each answer.
- [`examples/rust-extension`](https://github.com/EzyGang/ovid-native/tree/main/examples/rust-extension) adds a tool of its own in Rust.

### Your own tools

Write a capability in Python, or an extension in Rust on the published crates `ovid-native-core`, `ovid-native-process` and `ovid-native-ext`.
Your code then shares the root, the locks and the lifetime of the workspace session.
[Write your own capability](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/extend.md) lists the public modules and shows both ways.

## Safety

Ovid Native runs with all permissions of your user account. It is not a sandbox.

- A command can read and change each file that your account can reach.
- The file tools accept an absolute path outside the workspace. `WorkspaceFileReadsCapability(only_workspace=True)` keeps the reads inside.
- `SearchCapability` and `AstCapability` stay in the workspace. `FffCapability` accepts an absolute path outside of it.
- Approvals and permission rules prevent accidents. They do not stop a model or a person that wants to avoid them.

Use a container, a virtual machine or another user account when you need a boundary.
Your application selects the workspace root, the capabilities, the approvals and the limits. It also closes the workspace session.

## Ovid packages

| Package | Content | Needs |
| --- | --- | --- |
| [`ovid-core`](https://github.com/EzyGang/ovid-core) | Agents, models, tools, permissions, storage and servers | Python 3.14 |
| [`ovid-native`](https://github.com/EzyGang/ovid-native) | File, search, shell and undo tools, written in Rust | `ovid-core` with the same minor version |
| [`ovid-extensions`](https://github.com/EzyGang/ovid-extensions) | Plugins: `documents`, `lsp` and `github` | `ovid-core` 0.3.1 or newer |

`ovid-core` works alone. The other packages are optional.

Each release of `ovid-native` names the supported `ovid-core` versions in its dependencies, so a package installer selects a correct pair.
The Rust crates have the version of the `ovid-native` release that they come from.

## Status and support

The project is alpha software.
Before version 1.0, a minor release can change the public API.
Pin the minor version in your project, and read the [release notes](https://github.com/EzyGang/ovid-native/releases) before an update.

- Ask a question or report a bug in the [issues](https://github.com/EzyGang/ovid-native/issues).
- Report a vulnerability in private, as the [security policy](https://github.com/EzyGang/ovid-native/blob/main/SECURITY.md) describes.

## Contributing

[CONTRIBUTING.md](https://github.com/EzyGang/ovid-native/blob/main/CONTRIBUTING.md) describes the setup, the checks and the pull requests.
The [code of conduct](https://github.com/EzyGang/ovid-native/blob/main/CODE_OF_CONDUCT.md) applies to all contributions.

The [benchmarks](https://github.com/EzyGang/ovid-native/blob/main/benchmarks/README.md) measure the public Python API.

## License

Ovid Native has the [MIT License](https://github.com/EzyGang/ovid-native/blob/main/LICENSE).
