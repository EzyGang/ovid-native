# ovid-native-process

Process control for [Ovid Native](https://github.com/EzyGang/ovid-native) and its Rust extensions, on Linux, macOS and Windows.

- `ProcessScope` owns the processes of one command and stops them together. It is a process group on Unix and a Job Object on Windows.
- `Terminal` starts a process on a pseudoterminal.
- `sample_scopes` and `stop_orphans` record the processes of a scope, and stop them after the host process is gone.

A scope is not a sandbox. On Unix, a process that calls `setsid` or `setpgid` leaves it.

## Status

The crate is alpha software and has the same version as `ovid-native`.
Before version 1.0, a minor release can change the public API, so pin the minor version.

The [API documentation](https://docs.rs/ovid-native-process) describes each type.
The crate has the [MIT License](https://github.com/EzyGang/ovid-native/blob/main/LICENSE).
