# hermes-rust

A native [Hermes Agent](https://hermes-agent.nousresearch.com) plugin that helps agents
write, review and port Rust. It is a fork of Morgan Linton's
[Beautiful Rust](https://github.com/morganlinton/BeautifulRust), restructured as a Hermes
plugin, trimmed, and extended with a checking tool.

## What it adds

**Skills**, listed in every session and loaded only when a task needs them:

| Skill | Use |
|---|---|
| `rust:best-practices` | Writing or changing Rust: ownership, types and API design, errors and panics, idioms, async, unsafe and FFI, crates, docs, tests, performance |
| `rust:review` | Reviewing a file, crate or diff: findings ranked must/should/consider, each citing its rule and showing the fix |
| `rust:port` | Porting code to Rust, or replacing a whole system, while keeping its behavior |

Reference files load on demand: digests of the Rust API Guidelines, Effective Rust, Rust
Design Patterns, Microsoft's Pragmatic Rust Guidelines and the Google Rust Style Guide,
plus `verification.md` (proving work is done) and `system-rewrites.md`.

**Tool: `rust_check`.** Runs `cargo fmt --check`, `cargo clippy --all-targets -- -D
warnings`, the tests and optionally `cargo doc` in one call, and returns only the
problems: `file:line` diagnostics with lint codes, failing tests with their panic output,
and counts. It uses `cargo-nextest` when installed (doctests still run), defaults to
`--all-features`, and accepts a package, features, a test filter, extra clippy flags and
extra environment variables. It runs cargo, so build scripts run as they would in a
terminal.

**Lints.** `lints/lints.toml` and `lints/clippy.toml` are a drop-in clippy setup; every
lint in it is proven to fire by `scripts/check-lints.sh`.

## Install

```bash
hermes plugins install subzrk/hermes-rust --enable
```

Needs a Rust toolchain (`rustup`) for the tool; the skills work without one.
Recommended extras: `cargo install cargo-nextest cargo-mutants`.

## Development

```bash
python3 -m unittest discover -s tests   # rust_check and the example checker
python3 scripts/check-examples.py       # every Rust example in the skills compiles
bash scripts/check-lints.sh             # every lint in the drop-in set fires
bash scripts/upstream-status.sh         # unmerged Beautiful Rust changes
```

## Credits

The skills, digests, lint set and example checker come from
[Beautiful Rust](https://github.com/morganlinton/BeautifulRust) by Morgan Linton (MIT),
forked at v1.6.0. Upstream changes are merged in periodically. MIT licensed; see
`LICENSE`.
