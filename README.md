<h1 align="center">Ovid Native</h1>

<p align="center">
  Fast Rust-backed operations and typed tools for Ovid applications.
</p>

<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.14%2B-blue" alt="Python 3.14 or newer"></a>
  <a href="https://www.rust-lang.org/"><img src="https://img.shields.io/badge/Rust-stable-orange" alt="Stable Rust"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/version-0.4.0-indigo" alt="Version 0.4.0"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
  <a href="https://github.com/EzyGang/ovid-native/actions/workflows/ci.yml"><img src="https://github.com/EzyGang/ovid-native/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
</p>

---

Ovid Native gives Ovid applications fast workspace operations written in Rust. It supports guarded file access, path and text search, warm indexed search, and AST search and rewrites.

The package also provides typed tools and capabilities for [Ovid Core](https://github.com/EzyGang/ovid-core). Installing it does not add tools to an agent. Your application enables each capability.

Every wheel contains the full native API. The same package supports direct Python calls and agent tools.

**Documentation:** [Ovid Native guide](https://github.com/EzyGang/ovid-core/tree/main/docs/content/native)  
**Source:** https://github.com/EzyGang/ovid-native  
**Ovid Core:** https://github.com/EzyGang/ovid-core

---

## Contents

- [What Ovid Native provides](#what-ovid-native-provides)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Features](#features)
- [Add tools to an agent](#add-tools-to-an-agent)
- [Write your own capability](#write-your-own-capability)
- [Safety and ownership](#safety-and-ownership)
- [Platforms](#platforms)
- [Development](#development)
- [Contributing](#contributing)
- [License](#license)

## What Ovid Native provides

| Need | Implementation |
| --- | --- |
| Fast search | Rust path scanning, ripgrep search, and PCRE2 fallback |
| Repeated search | Long-lived FFF indexes for path and content lookup |
| Structural code work | ast-grep search and staged rewrites |
| Guarded file changes | Bounded reads, observations, writes, and patches |
| Workspace commands | Embedded Bash-compatible execution with bounded output, cancellation, and process-tree cleanup |
| Undo | Workspace snapshots in a separate Git repository, a tool hook, and an undo plan with conflicts |
| Typed Python API | Pydantic request and result models |
| Agent tools | Explicit Ovid capabilities with approval metadata |
| Custom storage | Ovid-owned protocols for commands, files, search, AST, views, and snapshots |

Rust owns native algorithms, resources, cancellation, and platform behavior. Python owns validation, tool contracts, approvals, timeouts, and error translation.

## Installation

Ovid Native requires Python 3.14 or newer.

With uv:

```bash
uv add ovid-native
```

With pip:

```bash
pip install ovid-native
```

You can record the native areas used by your application:

```bash
uv add 'ovid-native[files,search,fff,ast]'
```

Use the full profile when the application needs every native integration:

```bash
uv add 'ovid-native[all]'
```

The `images` extra installs Pillow for the image tool, and the full profile includes it. The other profiles install the same wheel as the base package. They record the application contract and may add Python-only dependencies later.

## Quick start

Use an engine directly when application code needs native search:

```python
import asyncio
from pathlib import Path

from ovid_native.search import GlobRequest, SearchEngine


async def main() -> None:
    search = SearchEngine(root=Path('/workspace/project'))
    result = await search.glob(
        GlobRequest(
            patterns=('src/**/*.py', 'tests'),
            file_type='file',
            limit=200,
        )
    )

    for match in result.matches:
        print(match.path)


asyncio.run(main())
```

Results are bounded and typed. Paths are relative to the workspace root.

Read the [workspace search guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/search.md) for search modes, limits, and pagination.

## Features

### Guarded workspace files

Read text with stable line observations. Write, edit, delete, move, and patch files under explicit policy. An edit, delete, or move fails when its observation is stale. A `write` needs no read. It creates a file or overwrites the complete existing file, also when nobody read the old content.

A relative path starts at the workspace root and cannot leave it. An absolute path can point outside the workspace root. A file outside the root follows the same rules, but its changes publish no change event. The application approval policy decides which of these writes run.

`WorkspaceFilesCapability` has no `read` tool. It registers the `file` scheme handler of the Ovid Core `read` tool. Add `ReadCapability` from `ovid_core.read` to the agent to read workspace files.

`WorkspaceFileReadsCapability` registers the same handler without the `write` and `edit` tools. Use it for an agent that must not change files.

`collect_file_use(messages)` from `ovid_native.files.file_use` lists the files that the tools of a conversation read and changed, for example for a summary.

In a `run_code` script, `edit` and `write` return an `EditScriptResult` instead of text. It lists each changed file with its operation, path, destination, new tag, and the lines around the change. A script read returns the plain text and the tag of the file. The script can give each tag to the next `edit` without another read. An edit can change only lines that a read or an earlier result returned.

The file layer supports plain lines, hashline edits, and exact patches. It preserves byte order marks, the line ending of each unchanged line, and final newlines when needed.

The `write` and `edit` tools refuse a text with the label of a known secret, such as `[secret: OPENAI_API_KEY]`, unless the file contains the label already. The file thus keeps the secret value that the model cannot see.

Give `NativeWorkspaceSession` a `state_dir` to journal hashline and patch edits. Each edit writes its pre-images before the first file changes. Call `recover()` when the workspace opens. It returns the files of an interrupted edit to their pre-images and reports files that changed after the crash as conflicts.

`WorkspaceSessionBuilder.create_native()` also accepts `state_dir` and `enabled_operations`. The builder gives both values to the session it builds. Without them, the session has no journal and enables the default native operations.

[Read the file guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/files.md)

### Workspace commands and jobs

`NativeWorkspaceSession.command` runs foreground commands through an embedded Bash-compatible shell from the shared workspace root.
Requests support an initial working directory inside or outside the workspace root, environment overrides, a 1–3600 second timeout, and bounded output.
Commands and jobs inherit the environment of the host process.
A name in `env_remove` is not inherited. A name in `env_remove` and in `env` gets the `env` value. On Windows, names compare without case.
A result returns the first `max_head_bytes` as `head`, the last bytes as `tail`, and the dropped byte count as `omitted_bytes`.
Give `artifact_path` to keep the full output in a new file when the output exceeds `max_output_bytes`.
The file has mode `0o600` on Unix and keeps at most `max_artifact_bytes` bytes: 64 MiB by default, 1 GiB at most.
`artifact_bytes` counts the bytes in the file, and `artifact_dropped_bytes` counts the bytes after its limit. Both are 0 when no file was written.
The file does not change `head`, `tail`, or `omitted_bytes`.
When the runner cannot create or write the file, for example because a file already exists at `artifact_path`, it stops the file and the command runs to its end.
The result then keeps `head`, `tail`, and `exit_code`, and `artifact_error` gives the reason without the path or the output. `artifact_bytes` counts the bytes written before the error.
A command that recurses without an end, for example through a function, `eval` or a trap, ends with an error such as `f: recursion too deep`.
A simple function can call itself 1,000 times, and about 300 times in a pipeline or in `$(...)`. The variable `FUNCNEST` sets a lower limit.
After the shell ends or the timeout expires and the scope stops, the command waits at most 250 ms for the end of its output.
A process outside the scope can still hold the output. `output_open` is then true, and the result does not contain the output that the process writes later.
Each run increases the workspace revision, also when the command fails, times out, or is cancelled.
The result reports the new revision as `workspace_revision`.
The session also publishes an `invalidate` change event for the working directory of the command. For a working directory outside the workspace root, the event invalidates the complete workspace.
The command itself is trusted host execution and can access paths outside the workspace. It is not a sandbox.
The embedding application owns the model-facing tool, non-interactive environment defaults, approval policy, and result presentation.

Commands run at the same time, in one session or in different sessions.
Each command owns a process scope: a Job Object on Windows and one process group on Unix.
When a command completes, times out, or is cancelled, Ovid Native stops every process in its scope.
Other processes of the host continue to run.
The scope has these limits:

- On Unix, a process that calls `setsid` or `setpgid` leaves the scope.
- On Windows, a process that another service starts, for example through WMI or the Task Scheduler, is outside the scope.
- A builtin runs inside the host process, not in a separate process. The scope cannot stop it.

`NativeWorkspaceSession.command_jobs` runs command jobs in the background.
Start a job, then poll its output by offset, send input, resize its terminal, signal it, wait for it, or list all jobs.
Each job keeps the first 64 KiB of its merged output and a rolling tail, and reports the bytes that it dropped.
A job keeps its process scope after its command ends, so its background processes continue to run.
A kill or terminate signal, the end of the 10-minute retention, and `session.close()` stop every process of the job.
A session runs at most 8 jobs at the same time, and all its jobs keep at most 8 MiB of output.
Each job always keeps its first 64 KiB and its last 64 KiB, also when the 8 MiB are full.
The end of a job increases the workspace revision.
The first poll, wait, or list that reports the end publishes an `invalidate` change event.

A job with `pty=True` runs on a pseudoterminal.
It does not use the embedded shell: `cmd.exe /d /s /c` runs it on Windows, and `/bin/sh -c` runs it on Unix.
The shell syntax of a PTY job therefore differs from a foreground command and from a job without a PTY.
Jobs do not survive a restart of the host process.

`parse_command` from `ovid_native.command.parse` returns what a command text runs, and runs nothing.
It uses the parser and the parser options of the embedded shell, so it does not describe the shell of a job with `pty=True`.
The call needs no workspace. It blocks its thread, so an async application calls it in a worker thread.

- `commands` holds each simple command in source order, also in a compound command, a function body, or a substitution at any depth.
- `words` and `assignments` hold the text after quote removal.
  A word with an `expansion` other than `none` keeps the source of the expansion in its text. The shell can pass another text, no word, or many words.
  `pattern` is a glob, a tilde or braces. `value` is the value of a parameter, a number, or the output of listed commands.
  `other` is an expansion that can run or change something that the result does not list, for example `${name@P}`, or a process substitution.
- `redirects` holds the files that redirections open. `here_texts` holds the texts of here-documents and here-strings.
- `compounds` holds the kind of each compound command and function definition.
- `rejected_texts` holds each command substitution that the parser rejects.

`CommandSyntaxError` means that the shell rejects the text.
`CommandParseLimitError` means that the text is too long or nested too deeply. The shell can still run such a text, up to 320 levels of nested commands.
The result does not contain a command that only the run can show, for example the value of a variable that `eval` runs.

`read_command` from `ovid_native.command.reading` also knows the programs that run another command, for example `sudo`, `xargs`, `bash -c` and `find -exec`.
Its `possible` commands are for a rule that denies, and its `certain` commands are for a rule that allows.
`possible` is `None` when the reader cannot follow the text, so a rule must deny the text or ask.

A host that dies without cleanup can leave command processes running.
With a `state_dir`, each host records the processes of its command and job scopes in `processes/<host pid>-<host start time>.record`.
One sampler reads only the scope members each 500 ms and writes the file only when they change.
A record keeps an optional `owner_tag` and a SHA-256 digest of the command, never the command text.
Call `await session.reap_orphans()` once at open to stop the recorded processes of dead hosts.
Reap skips the records of a host that still runs, and it never signals a process whose start time differs from the record.
On Windows, the Job Object stops the processes when the host dies.
On Linux, `PR_SET_PDEATHSIG` stops the direct children of the host. macOS relies on the records only.

[Read the command guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/command.md)

### Shell tools and background commands

`ShellCapability` gives a model the tool `shell`. `ShellJobsCapability` gives it tools to start, read and stop commands in the background.
The tools ask for approval by default. They remove the API keys of the model providers from the environment, and known secrets from the output.

Each tool of Ovid Native tells the [permission policy](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/control-permissions.md) of `ovid-core` which paths and commands its call reaches.

`ShellJobs` keeps the background commands of all conversations. It reports the end of each command to its conversation, and it stops all commands when the server ends.

[Read the shell guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/shell.md)

### Standalone file discovery

Import `find_ancestor_entry()`, `read_text_files()`, and `discover_named_files()` from `ovid_native.discovery.operations`.
These functions do not require a workspace session or agent service binding.
`read_text_files()` returns the files that it read in `TextFileBatch.files`, and it leaves out a missing file.
It returns each file that it cannot read in `TextFileBatch.skipped` with the path and the reason. A file with more than `max_bytes` is also there. The default limit is 1 MiB.
Named discovery respects repository ignore rules, skips hidden directories, and does not follow directory symlinks.
It skips the directory names in `NamedFileDiscoveryRequest.exclude_directories`. The default is no names. Pass `DEVELOPMENT_DIRECTORY_EXCLUSIONS` from `ovid_native.discovery.models` to skip common build and cache directories.
It bounds depth, results, and run time.
It checks the name directly in each traversed directory, so a file-level ignore rule cannot hide it.
Ignored directories remain excluded.

Import `find_program()` from `ovid_native.discovery.programs` to find an installed program that a project folder cannot replace.
It ignores the relative entries of `PATH` and each program in the folder `outside`.

`load_instruction_files()` from `ovid_native.discovery.instruction_files` finds and reads the rule files of a project, for example `AGENTS.md`, from the repository root down to a folder. `render_instruction_files()` makes one text for the model.

`read_git_facts()` from `ovid_native.discovery.git` returns the branch, the changed files and the last commits. With `trusted=False`, Git starts no program that the repository configures. `render_git_facts()` makes a text for the model.

[Read the guide for project rules and Git facts](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/project.md)

[Read the discovery guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/discovery.md)

### Workspace search

Find files by exact path, directory, or glob. Search UTF-8 text with literal strings, Rust regex, or PCRE2. Limits bound files, matches, bytes, context, and run time.

Ovid Native embeds the search libraries. It does not start an `rg` process.

`SearchCapability` and `FffCapability` take an optional `artifacts` store from `ovid_core.artifacts`.
With a store, the `grep` tool accepts `artifact://<id>` addresses in `scan.paths`. The FFF `grep` and `multi_grep` tools accept them in `constraints.include`.
These tools search the artifact files of the current conversation with the basic grep matcher and return a basic grep result. The file-byte limit for an artifact is 1 GiB.
FFF `plain` and `fuzzy` modes search an artifact as literal text, and `multi_grep` searches for any of its patterns.
An unknown address, or an artifact of another conversation, raises `SearchPathError`. A search cannot mix artifact addresses with workspace paths or globs.
The tool descriptions name `artifact://` only when the capability has a store.

[Read the search guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/search.md)

### Warm FFF search

Keep one workspace index for repeated path and content searches. FFF supports fuzzy path lookup, indexed grep, and multi-pattern grep. Each result reports whether the index and result page are complete.

In the default `watch` refresh mode, the index applies the file changes of native edits before the next query, without a full rescan.
After a command or another unreported change, the next query waits a short settle time for the file watcher.

`complete_path()` finds the files and folders for a text that a user types in an input field.

[Read the FFF guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/fff.md)

### AST search and rewrites

Use ast-grep patterns to find code by structure. Preview each rewrite before applying it. Apply checks the proposal, workspace revision, and source files again before writing.

[Read the AST guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/ast.md)

### Workspace snapshots and undo

`GitSnapshotStore` from `ovid_native.snapshots.git` keeps the files of a workspace as commits in its own bare Git repository. It needs `git` on the `PATH` and never writes to the repository of the project.

`SnapshotHook` takes a snapshot before the first tool call of a run that can change files, and one after the run. Your application keeps these records. `undo_last_turn` restores the files of the last prompt with all its runs, for example the runs after an approval. It refuses when somebody else changed them after the runs. A snapshot cannot tell who changed a file during a run, so each undo first keeps the present files, and `plan_redo` plans the way back. `build_undo_command` makes a server command of it. `plan_undo` finds the paths and the conflicts for an undo of your own.

The store ignores the Git configuration of the project and the user, and each `GIT_*` variable. It runs no hooks and starts no Git process in a nested repository.

[Read the snapshot guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/snapshots.md)

### Questions about images

`ViewImageCapability` from `ovid_native.images.capability` adds the tool `view_image` to a model that cannot read images. The tool sends an image file and a question to a second agent and returns its answer. It needs the `images` extra.

[Read the image guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/images.md)

## Add tools to an agent

Create one workspace session and add only the capabilities the agent needs:

```python
from pathlib import Path

from ovid_core.agents import AgentDefinition
from ovid_core.routing.models import ModelRef
from ovid_core.services import AgentServices
from ovid_native.ast import AstCapability
from ovid_native.search import SearchCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


workspace = NativeWorkspaceSession(root=Path('/workspace/project'))

definition = AgentDefinition[None, str](
    model=ModelRef(name='primary'),
    deps_type=type(None),
    output_type=str,
    services=AgentServices((create_workspace_binding(workspace),)),
    capabilities=(
        SearchCapability(),
        AstCapability(),
    ),
)
```

Pass the definition to an Ovid Core `AgentFactory`. Call `await workspace.close()` when the agent lifetime ends, or open the session with `async with`.

| Capability | ID | Agent tools |
| --- | --- | --- |
| `WorkspaceFilesCapability` | `ovid_native.files` | `write`, one selected edit mode, and the `file` handler of the Ovid Core `read` tool |
| `WorkspaceFileReadsCapability` | `ovid_native.file_reads` | none, only the `file` handler of the `read` tool |
| `SearchCapability` | `ovid_native.search` | `glob` and `grep` |
| `FffCapability` | `ovid_native.fff` | `find_files`, indexed `grep`, `multi_grep`, and optional `glob` |
| `AstCapability` | `ovid_native.ast` | `ast_grep`, `ast_edit_preview`, and `ast_edit_apply` |
| `ViewImageCapability` | `ovid_native.images` | `view_image` |
| `ShellCapability` | `ovid_native.shell` | `shell` |
| `ShellJobsCapability` | `ovid_native.shell_jobs` | `shell_start`, `shell_status`, `shell_output`, and `shell_cancel` |

Capabilities share the workspace root, native handle, observations, and lifecycle. Agent construction fails when a required service is missing.

By default, `FffCapability` and `AstCapability` defer their tools, including the optional `glob` tool of `FffCapability`. The model cannot see or call these tools before it loads the capability. To load a capability, the model calls `load_capability` with the capability ID: `ovid_native.fff` or `ovid_native.ast`. Pass `defer_loading=False` to make the tools ready at the start of a run. `SearchCapability` and `WorkspaceFilesCapability` take the same field, with the default `False`.

Each of these capabilities also takes `wire_names`, `descriptions`, and `instructions`. The `wire_names` and `descriptions` keys are the tool ID without the capability ID prefix, for example `write`, `edit.hashline`, or `grep`. The model sees the wire name. The default wire names are the names in the table. `SearchCapability` and `FffCapability` both have a `grep` tool, so rename one of them to use both in one agent:

```python
capabilities = (
    SearchCapability(),
    FffCapability(include_glob=True, wire_names={'grep': 'fff_grep', 'glob': 'fff_glob'}),
)
```

Configuration can also add these capabilities. The serialization name of each capability is its ID. Give the types to `AgentFactory(capability_types=...)` and put specs in `OvidConfig.capabilities`. The spec `args` are the constructor arguments. The agent definition must still bind the workspace service:

```python
config = OvidConfig(
    models=models,
    capabilities=({'type': 'ovid_native.fff', 'args': {'wire_names': {'grep': 'fff_grep'}}},),
)
factory = AgentFactory(
    config=config,
    capability_types=(WorkspaceFilesCapability, SearchCapability, FffCapability, AstCapability),
)
```

[`examples/coding_agent`](examples/coding_agent/README.md) is a complete coding agent that uses only `ovid-core` and `ovid-native`. It has approvals, undo, a background agent, a SQLite store, and a stdio server. [Build a coding agent](https://github.com/EzyGang/ovid-core/blob/main/docs/content/guides/build-a-coding-agent.md) builds it in small steps.

[`examples/document_assistant`](examples/document_assistant/README.md) is an agent that writes no code. It answers questions about a folder of documents over HTTP, with the sources of each answer.

## Write your own capability

Subclass `WorkspaceCapability` from `ovid_native.workspace.capability` to add your own workspace tools. `WorkspaceCapability` is a `ServiceCapability` from `ovid_core.plugins` for the workspace service key: `bind` resolves the session that the `workspace` field names and gives it to `_contribute`. Base your tools on the classes in `ovid_native.workspace.toolsets`. Use `run_native` and `run_native_translated` from `ovid_native.execution` to run blocking work off the event loop. `session.root` gives the canonical workspace root, or `None` for a rootless session.

A domain that must share the workspace session, such as git or a language server, is a workspace extension. Implement `WorkspaceExtension` from `ovid_native.workspace.extensions` with a namespaced `id`, such as `acme.git`, and an async `close()`. Register its factory with `WorkspaceSessionBuilder.with_extension(factory)`. `session.features` then contains the extension ID, and `session.get_extension('acme.git', GitService)` returns the instance. Override `_get_required_features` in your capability to require the ID. An independent domain uses its own service key and subclasses `ServiceCapability` from `ovid_core.plugins` directly.

A Rust extension shares the same workspace through a versioned C ABI capsule. Build a PyO3 extension on the published `ovid-native-ext` crate:

- `NativeWorkspaceSession.get_extension_workspace_v1()` returns the native workspace value and a change publisher. It refuses a rootless session and a session with provider overrides.
- `BorrowedWorkspace::from_py` reads the capsule of the native workspace value. It checks the capsule name, the ABI version, and the table size.
- The Rust code holds the shared write lock, records each change with `mark_file_changed`, and can check the lines that a reader observed.
- The Python wrapper publishes each change with the publisher, so FFF in `watch` mode sees it.

[`examples/rust-extension`](examples/rust-extension) is a complete workspace extension. Its CI job builds it with another Rust compiler version than the `ovid-native` wheel.

The [extension guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/extend.md) lists the public modules and the versioning promise. Modules with a leading underscore are private.

## Safety and ownership

Ovid Native runs as trusted code inside the application process. It is not a sandbox.

The application owns:

- the workspace root
- enabled capabilities
- file approval policy
- limits and timeouts
- workspace and index lifetime
- user-facing errors and fallbacks

Workspace search and AST operations reject paths outside the workspace. The FFF find, grep, and multi_grep operations accept an absolute include path outside the workspace. File operations accept an absolute path outside the workspace. Long operations support cooperative cancellation. File changes check policy and current observations.

## Platforms

Published wheels target:

- Windows x86-64
- Linux manylinux x86-64 and ARM64
- macOS x86-64 and ARM64

The source distribution includes the Rust source needed to build the extension.

## Development

Ovid Native uses uv, maturin, Cargo, Ruff, and ty.

Clone `ovid-native` next to `ovid-core`, then run:

```bash
uv sync
uv run maturin develop
uv run task ruff
uv run task ty-lint
uv run task rust-lint
uv run task rust-tests
uv run task tests
uv run task build
```

`maturin develop` installs the local Rust extension. Run it again after changing a Rust export.

Public benchmarks are in [`benchmarks/`](benchmarks/README.md).

## Contributing

1. Open an issue for a new native operation or public contract.
2. Create a branch from `main`.
3. Update Rust, Python wrappers, type stubs, and tests together.
4. Run the Python and Rust checks.
5. Open a pull request that explains the reason for the change.

Keep the Python and Cargo versions equal. Do not edit generated extensions, build output, or `Cargo.lock` by hand. See [AGENTS.md](AGENTS.md) for all repository rules.

## License

Ovid Native is licensed under the [MIT License](LICENSE).
