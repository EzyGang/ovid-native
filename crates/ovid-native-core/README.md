# ovid-native-core

Workspace primitives for Rust extensions of [Ovid Native](https://github.com/EzyGang/ovid-native).

A `Workspace` owns one root folder and gives these services:

- Paths that stay in the root folder
- A workspace revision, and a generation for each file
- One exclusive write guard across threads and processes
- An observation ledger, which records the lines that a reader saw
- Bounded scans with cancellation and deadlines

The crate does not use Python or PyO3.
A `Workspace` of this crate has its own state.
To share the workspace of a running `ovid_native` session, use [`ovid-native-ext`](https://crates.io/crates/ovid-native-ext).

## Status

The crate is alpha software and has the same version as `ovid-native`.
Before version 1.0, a minor release can change the public API, so pin the minor version.

The [API documentation](https://docs.rs/ovid-native-core) describes each type.
The crate has the [MIT License](https://github.com/EzyGang/ovid-native/blob/main/LICENSE).
