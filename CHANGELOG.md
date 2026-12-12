# Changelog

Versions follow [Semantic Versioning](https://semver.org/); the version lives in
`plugin.yaml`. Upstream releases merged in are named with their Beautiful Rust version.

## 1.0.0

First release as a native Hermes plugin, forked from Beautiful Rust v1.6.0 (`3557764`).

### Added

- `rust_check` tool: cargo fmt, clippy (`-D warnings`), tests (nextest when installed,
  doctests included) and optionally `cargo doc` in one call, returning grouped
  `file:line` diagnostics and failing tests instead of raw output.
- `skills/best-practices/references/verification.md`: proving work is done (tests that
  can fail, feature coverage, measuring before optimizing, checking subagent claims).
- `skills/port/references/system-rewrites.md`: replacing a running system (contract
  fixtures, hidden-behavior inventory, one backend at a time).
- FFI rule for C error paths that `longjmp` over Rust frames.
- `scripts/upstream-status.sh`: lists upstream Beautiful Rust changes not merged yet.

### Removed

- The hosted MCP server, packaging for other agents (Claude Code, Codex, Cursor,
  OpenAI), the eval cases and benchmarks, and the Bevy digest.

### Changed

- Skills renamed to `rust:best-practices`, `rust:review` and `rust:port`.
