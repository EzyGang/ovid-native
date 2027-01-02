<p align="center">
<a href="https://ovid.ezygang.digital/core/native/">
    <img src="https://raw.githubusercontent.com/EzyGang/ovid-native/main/.github/images/header.svg" alt="Ovid Native: workspace tools for AI agents, written in Rust">
</a>
<a href="https://github.com/EzyGang/ovid-native/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
<a href="https://pypi.org/project/ovid-native/"><img src="https://img.shields.io/pypi/v/ovid-native" alt="Version on PyPI"></a>
<a href="https://pypi.org/project/ovid-native/"><img src="https://img.shields.io/pypi/dm/ovid-native" alt="Downloads from PyPI"></a>
<a href="https://pypi.org/project/ovid-native/"><img src="https://img.shields.io/pypi/pyversions/ovid-native.svg?color=%2334D058" alt="Supported Python versions"></a>
<a href="https://github.com/EzyGang/ovid-native/actions/workflows/ci.yml"><img src="https://github.com/EzyGang/ovid-native/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
</p>

---

**Ovid Native** gives an AI agent the tools to work in a folder: read and edit files, search code, run commands, and undo changes. The operations are written in Rust, and the package has a typed Python API.

Add the tools to an agent of [Ovid Core](https://github.com/EzyGang/ovid-core), or call the engines directly from your Python code, without an agent.

**Documentation**: https://ovid.ezygang.digital/core/native/  
**Source Code**: https://github.com/EzyGang/ovid-native  
**Complete Example**: [Build a coding agent](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/build-a-coding-agent.md), from an empty folder to a complete agent

> The project is alpha software. Before version 1.0, a minor release can change the public API.

---

## Table of Contents

- [Why Ovid Native?](#why-ovid-native)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Core Features](#core-features)
  - [Files](#files)
  - [Search](#search)
  - [Syntax Trees](#syntax-trees)
  - [Commands](#commands)
  - [Snapshots and Undo](#snapshots-and-undo)
  - [Tools of an Agent](#tools-of-an-agent)
- [More Features](#more-features)
- [Examples](#examples)
- [API Quick Reference](#api-quick-reference)
- [Safety](#safety)
- [Ovid Packages](#ovid-packages)
- [Status and Support](#status-and-support)
- [Contributing](#contributing)
- [License](#license)

---

## Why Ovid Native?

An agent that works in a folder needs more than `open` and `subprocess`. Ovid Native has these parts ready.

**🦀 Rust Inside, Python Outside** — The engines for search, syntax trees and commands run in the Python process. You write only Python.

**✏️ Safe Edits** — An edit fails when its lines changed after the read. An interrupted edit can be rolled back.

**↩️ Undo** — Snapshots in a separate Git repository bring the files back, and do not touch the repository of the project.

**🔌 Opt-in by Design** — The package gives no tool to an agent by itself. Your application enables each one.

**🖐️ Approval First** — The tools that write files or run commands ask for an approval by default.

**✅ Typed and Tested** — The Python API has type annotations, and the CI enforces 100 % branch coverage of the Python code.

| Feature | What it solves |
| --- | --- |
| **Files** | Read, write, edit and patch files, and refuse an edit of lines that changed |
| **Search** | Find files and text with literals, Rust regex or PCRE2, without an `rg` program |
| **FFF index** | Repeat searches, tolerate typing errors, and complete paths in an input field |
| **Syntax trees** | Search and rewrite code by its structure, with a preview |
| **Commands** | Run a Bash-compatible shell with limits, background jobs, pseudoterminals and process cleanup |
| **Snapshots** | Undo the file changes of a prompt |

---

## Installation

Ovid Native needs Python 3.14 or newer. It installs Ovid Core as a dependency.

```bash
pip install ovid-native
# or
uv add ovid-native
# or
poetry add ovid-native
```

Each wheel contains all operations. Only the image tool needs an extra, `ovid-native[images]`, and `ovid-native[all]` includes it.
The [install guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/index.md#install-a-capability-profile) describes the other profile names.

| System | Wheels |
| --- | --- |
| Linux, manylinux | x86-64 and ARM64 |
| macOS | x86-64 and ARM64 |
| Windows | x86-64 |

On another system, the installer builds the package from the source distribution. This needs Rust 1.97 or newer and a C compiler.

---

## Quick Start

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


if __name__ == '__main__':
    asyncio.run(main())
```

The files that the agent reads go to your model provider.
To let the agent change files and run commands after an approval, follow the guide.

📖 **[Build a coding agent →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/build-a-coding-agent.md)**  
📖 **[Overview of the package →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/index.md)**

---

## Core Features

These examples call the engines directly. They need no model and no API key.
Put them into the body of this program, which opens a session for a folder:

```python
import asyncio
from pathlib import Path

from ovid_native.workspace.service import NativeWorkspaceSession


async def main() -> None:
    root = Path('my-project').resolve()
    root.mkdir(exist_ok=True)
    async with NativeWorkspaceSession(root=root) as workspace:
        ...  # Put an example here.


asyncio.run(main())
```

### Files

Write a file, and then change one part of it. An edit needs lines that a read or an earlier change returned, so it cannot overwrite a change that nobody saw.

```python
from ovid_native.files import ReplaceEditRequest, WorkspaceWriteRequest

await workspace.files.write_file(WorkspaceWriteRequest(path='app.py', content="def main():\n    print('Hello')\n"))
result = await workspace.files.replace(ReplaceEditRequest(path='app.py', old_string='Hello', new_string='Hi'))
print([change.path for change in result.changes])
```

[Full file guide →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/files.md)

### Search

Find files by their path, and search text in them. Searches respect `.gitignore`.

```python
from ovid_native.search import GlobRequest, GrepRequest, SearchScanOptions

files = await workspace.search.glob(GlobRequest(patterns=('**/*.py',), file_type='file', limit=20))
print([match.path for match in files.matches])

found = await workspace.search.grep(GrepRequest(pattern=r'def \w+', scan=SearchScanOptions(paths=('**/*.py',))))
for file in found.files:
    for line in file.matches:
        print(f'{file.path}:{line.range.start.line}: {line.line_text.strip()}')
```

[Full search guide →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/search.md) · [Index for repeated and fuzzy searches →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/fff.md)

### Syntax Trees

Search and rewrite code by its structure. A rewrite first gives you a preview, and then you apply exactly this preview.

```python
from ovid_native.ast import AstRewriteApplyRequest, AstRewriteOperation, AstRewritePreviewRequest, AstScanOptions

rename = AstRewriteOperation(pattern='print($VALUE)', replacement='logger.info($VALUE)')
scan = AstScanOptions(paths=('**/*.py',))
preview = await workspace.ast.preview_rewrite(AstRewritePreviewRequest(operations=(rename,), scan=scan))
for change in preview.changes:
    print(change.path, change.before, '->', change.after)

if preview.changes:
    await workspace.ast.apply_rewrite(AstRewriteApplyRequest(proposal_id=preview.proposal_id))
```

[Full AST guide →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/ast.md)

### Commands

Run a command in an embedded Bash-compatible shell, also on Windows. The end of a command stops its processes.

```python
from ovid_native.command.models import WorkspaceCommandRequest

ran = await workspace.command.execute(WorkspaceCommandRequest(command='echo "$PWD" | wc -c', timeout_seconds=60))
print(ran.exit_code, ran.tail)
```

[Full command guide →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/command.md) · [Shell tools for a model →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/shell.md)

### Snapshots and Undo

Keep the files of a folder at a point in time, and restore the files that changed. This needs `git` on the `PATH`.

```python
from ovid_native.snapshots.git import GitSnapshotStore

snapshots = GitSnapshotStore(Path.home() / '.my-agent' / 'snapshots')
before = await snapshots.snapshot(root)
(root / 'app.py').write_text('broken')

changed = await snapshots.diff(root, before)
await snapshots.restore(root, before, changed)
```

`SnapshotHook` takes the snapshots of an agent run, and `undo_last_turn` restores the files of the last prompt.

[Full snapshot guide →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/snapshots.md)

### Tools of an Agent

Add only the capabilities that the agent needs to `AgentDefinition.capabilities`:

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
The model loads the tools of `FffCapability` and `AstCapability` only when it needs them.

[Full agent tool guide →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/index.md#add-native-tools-to-an-agent)

---

## More Features

| Feature | Guide |
| --- | --- |
| Read what a command text runs, for your own permission rule | [Read a command](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/shell.md#read-a-command-for-your-own-rule) |
| Load `AGENTS.md` files and Git facts, also in a folder that nobody trusts | [Project rules](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/project.md) |
| Find files and programs without a workspace | [Discovery](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/discovery.md) |
| Let a model without image input ask about an image | [Images](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/images.md) |
| Write a capability in Python, or an extension in Rust on the crates `ovid-native-core`, `ovid-native-process` and `ovid-native-ext`. It shares the root, the locks and the lifetime of the session. | [Your own capability](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/extend.md) |

## Examples

- [`examples/coding_agent`](https://github.com/EzyGang/ovid-native/tree/main/examples/coding_agent) is a complete coding agent with approvals, undo, a background agent, a SQLite store and a stdio server.
- [`examples/document_assistant`](https://github.com/EzyGang/ovid-native/tree/main/examples/document_assistant) answers questions about a folder of documents over HTTP, with the sources of each answer.
- [`examples/rust-extension`](https://github.com/EzyGang/ovid-native/tree/main/examples/rust-extension) adds a tool of its own in Rust.

---

## API Quick Reference

| Name | Module | Purpose |
| --- | --- | --- |
| `NativeWorkspaceSession(root=...)` | `ovid_native.workspace.service` | One folder with its engines, locks and lifetime |
| `workspace.files` | `ovid_native.files` | `read_file`, `write_file`, `replace`, `patch`, `apply_patch` |
| `workspace.search` | `ovid_native.search` | `glob`, `grep` |
| `workspace.fff` | `ovid_native.fff` | `find`, `grep`, `grep_multiple` on a warm index |
| `workspace.ast` | `ovid_native.ast` | `search`, `preview_rewrite`, `apply_rewrite` |
| `workspace.command` | `ovid_native.command` | `execute` for one command |
| `workspace.command_jobs` | `ovid_native.command` | `start`, `poll`, `write`, `wait`, `signal` for background jobs |
| `GitSnapshotStore` | `ovid_native.snapshots.git` | `snapshot`, `diff`, `restore` |
| `create_workspace_binding` | `ovid_native.workspace.service` | Give the session to an agent |

[Full package guide →](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/index.md)

---

## Safety

Ovid Native runs with all permissions of your user account. It is not a sandbox.

- A command can read and change each file that your account can reach.
- The file tools accept an absolute path outside the workspace. `WorkspaceFileReadsCapability(only_workspace=True)` keeps the reads inside.
- `SearchCapability` and `AstCapability` stay in the workspace. `FffCapability` accepts an absolute path outside of it.
- Approvals and permission rules prevent accidents. They do not stop a model or a person that wants to avoid them.

Use a container, a virtual machine or another user account when you need a boundary.
Your application selects the workspace root, the capabilities, the approvals and the limits. It also closes the workspace session.

---

## Ovid Packages

| Package | Content | Needs |
| --- | --- | --- |
| [`ovid-core`](https://github.com/EzyGang/ovid-core) | Agents, models, tools, permissions, storage and servers | Python 3.14 |
| [`ovid-native`](https://github.com/EzyGang/ovid-native) | File, search, shell and undo tools, written in Rust | `ovid-core` with the same minor version |
| [`ovid-extensions`](https://github.com/EzyGang/ovid-extensions) | Plugins: `documents`, `lsp` and `github` | `ovid-core` 0.3.1 or newer |

Each release of `ovid-native` names the supported `ovid-core` versions in its dependencies, so a package installer selects a correct pair.
The Rust crates have the version of the `ovid-native` release that they come from.

## Status and Support

The project is alpha software.
Pin the minor version in your project, and read the [release notes](https://github.com/EzyGang/ovid-native/releases) before an update.

- Ask a question or report a bug in the [issues](https://github.com/EzyGang/ovid-native/issues).
- Report a vulnerability in private, as the [security policy](https://github.com/EzyGang/ovid-native/blob/main/SECURITY.md) describes.

## Contributing

To contribute, first discuss a new operation in the [issues](https://github.com/EzyGang/ovid-native/issues), and then open a pull request.
[CONTRIBUTING.md](https://github.com/EzyGang/ovid-native/blob/main/CONTRIBUTING.md) describes the setup and the checks.
The [code of conduct](https://github.com/EzyGang/ovid-native/blob/main/CODE_OF_CONDUCT.md) applies to all contributions.
The [benchmarks](https://github.com/EzyGang/ovid-native/blob/main/benchmarks/README.md) measure the public Python API.

## License

This project has the MIT License. See the [LICENSE](https://github.com/EzyGang/ovid-native/blob/main/LICENSE) file for details.
