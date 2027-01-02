# Rust extension

This example adds a Rust operation of its own to the workspace of an `ovid_native` session.
`TextWriter` writes a text file from Rust. It uses the same write lock, revision and change events as the built-in file tools.

[Write a Rust extension](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/extend.md#write-a-rust-extension) explains each step.

## Files

| File | Content |
| --- | --- |
| `src/lib.rs` | The PyO3 module, which gets the workspace with `BorrowedWorkspace` from `ovid-native-ext` |
| `python/acme_text_writer/writer.py` | `TextWriter`, the workspace extension that calls Rust and publishes each change |
| `python/acme_text_writer/_native.pyi` | The types of the Rust functions |
| `tests/test_text_writer.py` | The write lock, the revision, the change events and the refusals |

## Build and test

You need the development setup of this repository, as [CONTRIBUTING.md](../../CONTRIBUTING.md#development-setup) describes.
Run these commands in this folder:

```bash
uv run --no-sync --project ../.. maturin develop
uv run --no-sync --project ../.. pytest
```

## Use the extension

Register the class when you build the session, and get the instance by its ID:

```python
import asyncio
from pathlib import Path

from acme_text_writer.writer import TextWriter
from ovid_native.workspace.builder import WorkspaceSessionBuilder


async def main() -> None:
    builder = WorkspaceSessionBuilder.create_native(root=Path.cwd()).with_extension(TextWriter)
    async with builder.build() as workspace:
        writer = workspace.get_extension('acme.text_writer', TextWriter)
        await writer.write_text('notes.txt', 'Hello.\n')


asyncio.run(main())
```

## Copy the example

In your own repository, replace the `path` of each `ovid-native` crate in `Cargo.toml` with its published version.
Then change the package name, the module name and the ID `acme.text_writer`.
