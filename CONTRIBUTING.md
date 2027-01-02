# Contributing

Thank you for contributing to Ovid Native.
The [code of conduct](CODE_OF_CONDUCT.md) applies to all project spaces.

## Before you start

Search existing issues before you create an issue.
Open an issue before you add a native operation or a public contract.
Report a vulnerability as the [security policy](SECURITY.md) describes, not in a public issue.
Keep each pull request focused on one change.

Read [AGENTS.md](AGENTS.md) before you write code.
It contains the architecture, the code rules and the rules for the boundary between Python and Rust.

## Development setup

Install these tools:

- [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python 3.14 and all Python dependencies
- [rustup](https://rustup.rs/), which installs the stable Rust toolchain from `rust-toolchain.toml`
- a C compiler for the native dependencies

The development environment uses `ovid-core` from the folder next to this repository.
Clone both repositories into the same parent folder:

```bash
git clone https://github.com/EzyGang/ovid-core.git
git clone https://github.com/EzyGang/ovid-native.git
cd ovid-native
uv sync
uv run maturin develop
```

Run `uv run maturin develop` again after each change of the Rust code and before you run the Python tests.

## Make a change

Create a branch from `main`.
Follow the existing code and test patterns.
Update the Rust code, the Python wrapper, `python/ovid_native/_native.pyi` and the tests together.
The user guides are in `docs/content/native` of `ovid-core`.
Open a second pull request there when public behavior changes.

### Tests

Add a test for each new behavior and each corrected defect.
Test the public Python API against the installed extension.
Put the Rust tests of a domain in its `tests` folder.
The Python tests must keep 100% branch coverage.
Do not weaken a check, a threshold or an assertion to make a change pass.

Run one test file while you work:

```bash
uv run pytest --no-cov tests/<test file>
```

### Public API

The [extension guide](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/extend.md) lists the public modules of `ovid_native`.
The crates `ovid-native-core`, `ovid-native-ext` and `ovid-native-process` are also public.
Describe each change of a public name, signature or stored format in the pull request.
The "Extension ABI" section of [AGENTS.md](AGENTS.md) contains the rules for the workspace capsule.

## Validate the change

Format the code:

```bash
uv run task ruff
uv run task rust
```

Run all completion checks:

```bash
uv run task checks
uv run task rust-tests
uv run maturin develop
uv run task tests
uv run task build
```

`uv run task checks` runs Ruff, ty, rustfmt, Clippy and [Aposlop](https://github.com/EzyGang/aposlop).

## Open a pull request

Explain the problem, the solution and the validation results.
Link the related issue when one exists.

A pull request requires the configured checks and one approval.
The branch must be up to date with `main`.
The author must resolve all review conversations.
