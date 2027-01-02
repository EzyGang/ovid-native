# Repository Guidelines

## Project

`ovid-native` is the native implementation package for Ovid applications. One PyO3 extension contains every first-party Rust operation. Third parties build their own extensions on the published crates. Typed Python models, tools, toolsets, and capabilities connect those operations to `ovid-core`.

Keep this as one distribution. The single distribution covers first-party operations. Do not split search, files, AST, process, terminal, desktop, media, or future native operations into separate Python packages. Every wheel must expose the same supported native surface. Third parties ship their own wheels on top of the published crates.

`ovid-native` is optional. `ovid-core` never depends on it. Installing this package must not add tools to an agent. Applications choose each capability explicitly.

## Architecture and dependency rules

Use this dependency direction:

```text
Ovid application
      |
      v
ovid_native Python API ------> ovid_core public contracts
      |
      v
private PyO3 module
      |
      v
Rust implementation
```

Place code according to ownership:

- Put algorithms, native resources, platform behavior, concurrency, and cancellation in Rust.
- Put validation, public models, tool contracts, approvals, timeouts, and error translation in Python.
- Put a mechanism for files, shells or workspaces that another agent builder could use here, also when only one application uses it now.
- Take each choice of an application as a parameter. A default must not weaken safety.
- Declare which paths and commands a tool call touches. `ovid-core` owns the decision about the permission.
- Put prompts, tool selection, approval modes, rule contents, rendering, config discovery, and fallback policy in the application.
- Never import `pydantic_ai` or provider SDK runtime types from `ovid-native`.
- Never add an `ovid-native` dependency to `ovid-core`.

Keep the PyO3 boundary small. Pass validated scalars or purpose-built native values. Return typed native results. Do not send JSON, Pydantic models, agent contexts, or application services through the boundary.

## Folder structure

Mirror each domain across Rust, Python, tests, and documentation. The Cargo workspace root is the `ovid-native` extension. The published `ovid-native-core` and `ovid-native-process` crates do not use PyO3. The published `ovid-native-ext` crate gives third-party PyO3 extensions access to the workspace capsule:

```text
crates/
├── ovid-native-core/                 Published workspace handle, path containment, scan, and observation ledger
├── ovid-native-ext/                  Published capsule ABI and safe workspace access for third-party extensions
└── ovid-native-process/              Published process scopes, pseudoterminals, and orphan cleanup
src/
├── <domain>/                         Rust algorithms and PyO3 exports
├── workspace/                        Native workspace session, and the capsule for Rust extensions
└── lib.rs                            Private extension module
python/ovid_native/
├── <domain>/                         Models, engines, tools, and capabilities
├── workspace/                        Workspace session, builder, and contracts that the domains share
├── _native.pyi                       Type declarations for Rust exports
├── execution.py                      Public shared boundary execution
├── runtime.py                        Check of the native API version
└── __init__.py                       Empty by design
tests/
└── test_<domain>_*.py                Python and installed-extension contracts
benchmarks/                           Public end-to-end performance contracts
examples/
├── coding_agent/                     Complete coding agent, which the guide in ovid-core builds
├── document_assistant/               Agent that answers questions about documents over HTTP
└── rust-extension/                   Third-party Rust extension, outside the Cargo workspace
../ovid-core/docs/content/native/     User guides
```

A search domain change should look like this:

```text
src/search/                           Native search implementation
python/ovid_native/search/
├── models.py
├── engine.py
├── tools.py
├── capability.py
└── errors.py
tests/test_search_*.py
../ovid-core/docs/content/native/search.md
```

Organize code by domain, not by language-level type or release stage. Do not create generic `schemas`, `dto`, `interfaces`, `utils`, or `helpers` packages. Add shared code only after more than one domain needs it.

Keep cross-domain boundary code at the nearest shared package level. `python/ovid_native/execution.py` is one example.

Generated extensions, Python caches, `target/`, `dist/`, coverage output, and documentation site output are build state. Do not edit or commit them.

## Package and version rules

- The distribution is `ovid-native`.
- The import package is `ovid_native`.
- The private extension is `ovid_native._native`.
- Keep the versions in `pyproject.toml` and `Cargo.toml` equal. `Cargo.toml` and the crates also pin each internal crate to this version, and `examples/rust-extension` uses it too.
- Cargo generates `Cargo.lock`, and uv generates `uv.lock`. Commit both, and update each with its tool. Never edit them by hand.
- Follow semantic versioning independently from `ovid-core`.
- Declare the supported `ovid-core` range in `pyproject.toml`.
- Increment the native API version from `_native.get_runtime_info()` when Python and Rust become incompatible.

## Release process

When `ovid-native` needs a new `ovid-core` version, release `ovid-core` first.

1. Put the release changes on an `rc/<version>` branch, including the version bump.
2. The owner tags `v<version>` on that branch and creates the GitHub release of the tag. Its notes are the changelog.
3. The owner runs the manual "Build and Publish" workflow on the tag. It publishes the wheels and the source distribution to PyPI and attaches the files to the GitHub release.
4. The owner pushes the tag `ovid-crates-v<version>`. It publishes `ovid-native-process`, `ovid-native-core`, and `ovid-native-ext` to crates.io. The tag version must equal the workspace version and every internal version pin.
5. Merge the `rc/<version>` branch into `main`.

Each source distribution must contain all Rust source and workspace dependencies required for its build.

## Development commands

Clone `ovid-core` into the same parent folder, because `uv sync` installs it from `../ovid-core`.
Run commands from the repository root:

| Command | Effect |
| --- | --- |
| `uv sync` | Install the locked dependencies and build the extension |
| `uv run maturin develop` | Build the extension again. Run it after changing Rust code and before the Python tests. |
| `uv run task ruff` | Format the Python code and apply the lint fixes |
| `uv run task rust` | Format the Rust code |
| `uv run task checks` | Run the static quality gates: Ruff lint, ty, rustfmt, Clippy, and Aposlop |
| `uv run task rust-tests` | Run the Rust tests |
| `uv run task tests` | Run the Python tests with the coverage check |
| `uv run pytest --no-cov <path>` | Run some Python tests without the coverage check |
| `uv run task build` | Build the release wheel and the source distribution |

## Python rules

### Types and models

- Target Python 3.14. Use current generic syntax instead of `TypeVar` or `ParamSpec` declarations.
- Annotate every parameter and return value. Parameterize every collection.
- Use a precise type when possible. Use `Any` when the value is truly dynamic. Do not use `object` as a substitute.
- Do not silence ty. Fix the type model or report the blocker.
- Public structured DTOs inherit `ovid_core.models.BaseModel`. UUID-like root values inherit `BaseRootModel`.
- Use Pydantic models for validated data. Use plain classes for engines, native handles, factories, routers, and stores.
- Return typed models for complex results. Do not return unstructured dictionaries or lists of dictionaries.

### Naming and imports

- Use `snake_case` for modules, functions, and variables. Use `PascalCase` for types.
- Ruff controls formatting: 120-column lines, four spaces, single quotes, and sorted imports.
- Use keyword arguments when a call passes several values.
- Use f-strings for interpolation. Do not use `.format()`, `%` formatting, or string concatenation for templates.
- Avoid local imports. Break import cycles by changing module boundaries first.
- Keep `python/ovid_native/__init__.py` empty. Consumers import from the domain that owns a symbol.
- Do not define `__all__` or add package-level re-exports.
- Start each function and method name with a verb that tells what the function does, for example `get_`, `build_`, `create_`, `parse_`, `read_`, `convert_`, `find_`, or `apply_`. A verb that does not tell what the function does is not sufficient. Start a boolean query with `is_`, `has_`, `can_`, or `should_`.
- Start a hook method that a `before_*`, `after_*`, or `on_*` event calls with `handle_`, for example `handle_before_tool` or `handle_session_start`.
- These names are exceptions to the verb rule: dunder methods, `@property` and `@cached_property` members, names that a third-party base class or protocol sets, pytest fixtures, test functions, and Python `new`, `from_*`, and `with_*` constructors and builder methods. In Rust, `new`, `with_*`, `as_*`, `to_*`, `into_*`, simple field getters, standard trait methods, and PyO3 `#[new]` are exceptions.
- Apply the verb rule to PyO3 exports, `_native.pyi` stubs, private helpers, and test helpers.

### Boundary and runtime behavior

- Map validated fields directly into PyO3 calls. Avoid `model_dump()`, JSON, and temporary dictionaries when typed arguments are enough.
- Imports may load the extension but must not start threads, inspect workspaces, read credentials, spawn processes, or activate tools.
- Use async for filesystem, process, terminal, network, and tool I/O. Do not block the event loop.
- Raise narrow exceptions and preserve causes. Never include secrets, credentials, signed URLs, or sensitive file content in errors.
- Keep functions within 40 lines and files within 250 lines unless the behavior cannot be split cleanly.
- Use guard clauses and shallow indentation.
- Separate setup, decisions, side effects, and return values with blank lines.
- Add an abstraction only when it removes real duplication or isolates the Python/Rust boundary.
- Do not create a module-level constant, adapter, helper, or alias with exactly one consumer. Inline it at the use site.
- Add comments or docstrings only when a critical rule is not clear from names and types.

## Rust rules

Target stable Rust with edition 2024. `rustfmt` and Clippy control formatting and linting. Unsafe Rust is forbidden unless a reviewed native operation cannot use a safe abstraction. The "Extension ABI" section names the only places that can contain unsafe Rust.

### Types and errors

- Put trait bounds in `where` clauses.
- Use conventional generic names: `S` for streams, `Fut` for futures, and `F` for functions.
- Add generic conversion only when callers need more than one input type.
- Derive `Copy`, `Clone`, `Eq`, `PartialEq`, `Hash`, and `Debug` for public value types when fields allow it.
- Derive `Default` only when the default has a clear meaning.
- Mark side-effect-free result functions `#[must_use]` when ignoring the value is almost always a bug.
- Prefer `Self` inside an implementation.
- Return narrow errors for expected failures. Do not panic for input, platform, cancellation, filesystem, process, or parse errors.
- Never use `unwrap`, `expect`, `todo!`, `unimplemented!`, or placeholder success values in runtime code.

### Control flow and modules

- Use `.to_owned()` to convert `&str` to `String`.
- Prefer `Box::pin(async { ... })` to `.boxed()`.
- Use early returns for failure or absence.
- Use `match` when both variants have behavior. Use `=> (),` for an intentionally empty arm.
- Use full logging macro paths such as `tracing::debug!`.
- Do not create a `const`, `static`, helper, type alias, or wrapper with exactly one consumer. Inline it at the use site.

Order imports in separate groups: `std`, external crates, `crate`, local modules, then sparse re-exports. Use one `use` declaration per crate.

Order file contents for a first-time reader:

1. public types
2. public functions
3. private types
4. implementations and private helpers in call order

Documentation comments state API guarantees. Do not explain private code that is already clear from its name and type.

## PyO3 boundary rules

- Use maturin as the only Python build backend.
- Keep the extension private as `ovid_native._native`.
- Update `_native.pyi` with every Rust export change.
- Keep the normal wheel compatible with `abi3-py314`.
- Release the GIL for blocking or CPU-bound work.
- Do not keep borrowed Python values across an await point.
- Long operations receive and check cooperative cancellation state.
- Cross the boundary once per result or bounded stream item, not once per byte or AST node.
- Do not expose pointers, Rust lifetimes, Tokio handles, Pydantic AI values, or provider SDK objects. A versioned C ABI capsule is the only allowed pointer exposure.
- Start runtimes and worker pools lazily from explicit operations, not during module loading.
- Native code is trusted in-process code, not a sandbox. Python tool wrappers must keep Ovid approval and policy checks.

Free-threaded CPython support is explicit. Declare the module with `#[pymodule(gil_used = true)]` until every export and native handle is thread-safe and tested on Python 3.14t. PyO3 0.28 and later treat a plain `#[pymodule]` as GIL-independent.

## Extension ABI

`NativeWorkspace.__ovid_capsule__()` returns a capsule named `ovid_native.workspace.v1`. The capsule holds the `OvidWorkspaceApiV1` function table from `ovid_native_ext::abi`. Third-party extensions call the table through `ovid_native_ext::BorrowedWorkspace`. Python code gets the capsule owner from `NativeWorkspaceSession.get_extension_workspace_v1()`.

- Keep the table `#[repr(C)]`. Never expose a Rust layout, such as `Arc`, through the table.
- Start each table version with the `u32` fields `abi_version` and `struct_size`.
- Add a field only at the end of the table, and increase `struct_size`. A consumer checks that `struct_size` covers each field that it reads.
- For a breaking change, use a new capsule name and increment the major `abi_version`.
- Make every entry `extern "C"`. Each entry catches panics and returns an `OvidStatus`. A panic must not cross the C ABI.
- Keep `retain` and `release` balanced. The capsule owns one handle reference and releases it when Python destroys the capsule.
- Publish change events at the Python level with `WorkspaceChangePublisher`. The capsule never calls Python.
- Put unsafe Rust only in `crates/ovid-native-process`, the capsule module `src/workspace/python/capsule`, and `crates/ovid-native-ext`.
- The capsule module holds the only `#[allow(unsafe_code)]` of the `ovid-native` crate. The `ovid-native` crate denies `unsafe_code`, and `ovid-native-core` forbids it.
- Give each unsafe block a `// SAFETY:` comment. Deny `unsafe_op_in_unsafe_fn` and `clippy::undocumented_unsafe_blocks` in each unsafe place.
- Build `examples/rust-extension` in CI with another rustc minor version than the main build. Run its tests against the new `ovid-native` wheel.

## Capabilities and platform behavior

- Each operation is callable through its owning Python domain.
- Group related operations in a `BaseToolset` only when the group has a clear shared lifecycle.
- Capabilities add tools only when the application passes them to `AgentFactory`.
- Namespace stable capability and tool IDs under `ovid_native`.
- Treat duplicate IDs and implicit overrides as errors.
- Keep Rust operations domain-neutral. Agent roles, prompts, repository policy, reviews, and UI belong to the application.
- Report unsupported platforms with typed errors. Never use a no-op or unrelated Python fallback.
- `AgentDefinition.tool_approval` can override every Ovid tool approval value for one agent.
- A `None` override keeps each tool default. A supplied `ToolApproval` replaces every Ovid tool default.
- The override does not change tools from a Pydantic AI capability passthrough.

Publish standard wheels and one source distribution. Do not add an import-time downloader or custom binary cache.

Supported wheel families are Windows x86-64, Linux manylinux x86-64 and ARM64, and macOS x86-64 and ARM64. Add another platform only for a supported consumer.

Use a conservative CPU baseline and runtime feature detection. Prefer pure-Rust dependencies. A system-library dependency needs a wheel portability plan before it lands.

Do not publish different native APIs behind Cargo feature combinations for the same package version.

## Benchmark rules

Public benchmarks live in `benchmarks/`. Measure through `SearchEngine`, `AstEngine`, `FffEngine`, and the workspace observation service so results include validation, PyO3 conversion, native work, and result mapping.

- Use deterministic generated fixtures.
- Do not benchmark the checkout, network services, provider calls, agent loops, or clock-dependent data.
- Finish FFF indexing before timing warm queries.
- Keep scenario IDs stable.
- Increment `FIXTURE_VERSION` when fixtures change and `SUITE_VERSION` when scenarios or measured limits change.
- Keep fixture setup, rewrite preparation, restoration, and cleanup outside timed sections.
- Never overwrite a raw result.
- Compare only records with the same suite, fixture, machine, Python, and build profile.
  Treat a result as a regression only when all conditions apply:

- statistical significance
- at least 10 percent slower
- at least 2 milliseconds slower

Use these commands:

```bash
uv run task benchmark -- --scenario <name>
uv run task benchmark-record -- --record-version <version>
uv run task benchmark-report
```

## Testing and validation

For each native operation, test:

- Rust success and failure behavior
- the public Python wrapper against the installed extension
- cancellation and cleanup for long or resource-owning work
- unsupported-platform behavior when relevant
- one smoke path through the public Python API

Keep Rust test code out of production files:

- Put the Rust tests of a domain in the `<domain>/tests/` folder. Start with `<domain>/tests/mod.rs` and split the tests into files in that folder. A small domain can have one file `<domain>/tests.rs`.
- A production file can contain only one test item: `#[cfg(test)] mod tests;`.
- Do not put a `*_tests.rs`, `tests_*.rs`, or `test_fixtures.rs` module next to production files.
- Do not add a production function or a `#[cfg(test)]` block that only tests use. When a test must change production behavior, let the test inject a hook.
- A test reaches a private item of its domain through `super::`.

Use `mocker: MockerFixture` for every Python double, patch, spy, or environment change. Do not use `unittest.mock`, `monkeypatch`, or another mocking helper.

Before completion, run:

```bash
uv run ruff format --check ./python/ovid_native ./tests ./benchmarks ./examples
uv run task checks
uv run task rust-tests
uv run maturin develop
uv run task tests
uv run task build
```

The Python integration layer requires 100% branch coverage. Install the built wheel in a clean environment and exercise a changed operation. For release changes, also build and install the source distribution in isolation.

Do not weaken checks or thresholds. If a repository problem blocks a check, report the exact blocker.

### Aposlop

Aposlop finds duplicate code, high complexity, and long files. `uv run task checks` includes it, and `uv run task aposlop` runs it alone.

- The task runs `uvx aposlop@latest`, so local runs and CI always use the newest release, even when an older Aposlop is installed as a uv tool.
- Inspect the findings with `uvx aposlop@latest . --format json`.
- Keep production duplicate, complexity, and file-length findings at zero without adding unreviewed ignores or weakening the policy.
- The skills in `.agents/skills/aposlop*` describe how to change code, change tests, and resolve a finding.

## Output

Use ASD-STE100 Issue 9 as the writing guide.

- Use one term for one meaning. Keep API names and necessary technical nouns exact.
- Use active voice unless the actor is unknown.
- Limit descriptive sentences to 25 words.
- Limit procedural sentences to 20 words and one instruction.
- Write each complete sentence on one Markdown line. Do not wrap a sentence manually.
- Use a vertical list when one sentence contains many items or actions.
- Give information in a general-to-specific order.
- Keep examples small and make each prerequisite explicit.
- Do not use contractions or semicolons.
- Use no more than six sentences in one paragraph.
- Write for readers who do not know this conversation.
- Do not include intermediate steps or breadcrumbs.
- Present final code, comments, and output without development history.
