# Guidopress Rust port

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only. Not a medical device.

The Python tree is the frozen reference. This crate implements the same editorial API, captures golden parity, and adds an optional advisory AI layer that is off by default.

```bash
cargo test --all-features
cargo run --all-features --bin guidopress-parity -- --check
```

See [docs/DEVELOPER_SPEC.md](../docs/DEVELOPER_SPEC.md) and [docs/USER_MANUAL.md](../docs/USER_MANUAL.md).
