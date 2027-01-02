# ovid-native-ext

Access to the workspace of an `ovid_native` session for PyO3 extensions in Rust.
[Ovid Native](https://github.com/EzyGang/ovid-native) gives AI agents tools for files, search and shell commands.

`BorrowedWorkspace` shares these services with the native operations of the session:

- The workspace root
- The exclusive write lock
- The workspace revision and the file generations
- The observation ledger

Each call goes through a versioned C function table.
Thus your extension and `ovid-native` can use different Rust compilers and different crate versions.

Read [Write a Rust extension](https://github.com/EzyGang/ovid-core/blob/main/docs/content/native/extend.md#write-a-rust-extension), or start from the [complete example](https://github.com/EzyGang/ovid-native/tree/main/examples/rust-extension).

## Status

The crate is alpha software and has the same version as `ovid-native`.
Before version 1.0, a minor release can change the public API, so pin the minor version.

The [API documentation](https://docs.rs/ovid-native-ext) describes each type.
The crate has the [MIT License](https://github.com/EzyGang/ovid-native/blob/main/LICENSE).
