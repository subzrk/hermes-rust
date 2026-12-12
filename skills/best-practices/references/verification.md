# Verification: proving Rust work is done

Lessons from real multi-crate work, not from a style guide. Each rule exists because
skipping it shipped a defect that every check reported as green.

## Checks that prove something

- **Run the checks yourself and quote their result.** "Should compile" is not a result.
  Report the test count and the clippy/fmt status from the actual run.
- **Check the shipped feature set.** `cargo test` with default features can skip whole
  modules behind `#[cfg(feature = ...)]`. Run `--all-features` (or the product's exact
  feature list) at least once before calling a change finished, and say which set you
  ran.
- **A new test must be able to fail.** After writing a test for a fix, break the fix on
  purpose (revert one line, flip a condition) and confirm the test goes red, then
  restore it. A test that passes against broken code proves nothing. `cargo mutants`
  automates this over a whole file or crate:
  `cargo mutants --file src/parser.rs` lists mutations no test caught.
- **Transcribed expectations are not differential tests.** Copying another
  implementation's expected values into Rust tests only checks what the author
  remembered. When an original implementation exists, run both on the same inputs and
  compare outputs.
- **Guard rules with tests, not reviews.** A rule such as "no raw `lua_error` from Rust"
  or "every `unsafe` block has a `SAFETY:` comment" belongs in a test that scans the
  source and fails on a new violation, with an explicit allowlist for reviewed cases.

## Flaky and pre-existing failures

- Before blaming your change for a failing test, run the same test on the base commit.
  If it fails there too, say so and keep it out of your change's verdict.
- A test that fails only sometimes is a bug, usually shared state (temp paths, ports,
  globals, `HashMap` order). Record it instead of retrying until green.

## Performance

- **Measure before fixing.** Time the slow operation by phase (`Instant::now()` probes or
  `tracing` spans around each stage) and fix the biggest phase first. Guessing the cause
  usually optimizes the wrong stage.
- **Compare like with like:** same build profile (`--release`), same data, same machine,
  several runs.
- Remove the probes after the fix, or keep them behind a feature or log level.

## Unsafe and FFI

- Run Miri over code with `unsafe` (`cargo +nightly miri test`); it does not run FFI
  calls, so test the FFI layer separately under AddressSanitizer
  (`RUSTFLAGS=-Zsanitizer=address cargo +nightly test --target <host>`).
- Test the failure paths of FFI calls: allocation failure, error returns, null pointers.
  A harness that makes the C side fail at every point in turn finds leaks that the happy
  path never shows.

## Work done by other agents

- A subagent's "all tests pass" is a claim, not evidence. Re-run the checks on its branch
  before merging, and read the diff for scope creep and silenced lints
  (`#[allow]`, `#[ignore]`, deleted tests).
