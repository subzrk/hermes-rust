# Rewriting a whole system in Rust

`SKILL.md` covers porting a module or a file. This file covers replacing a running
system (a server, a host, an engine) whose callers must not notice the swap. The rules
come from a C++-to-Rust rewrite where the unit tests were green and the system still
behaved differently.

## 1. Record the old system's contract first

- Before porting, capture what the original exposes to its callers as fixtures checked
  into the repo: command and tool lists with their schemas, error codes and messages,
  output files, protocol transcripts. Generate them by running the original, not by
  reading its code.
- Compare the Rust system against those fixtures in a test. Every difference is either
  fixed or listed as a deliberate change with its reason (for example a
  `replacements` section in the fixture plus a line in the porting notes). A compare
  that reports "0 differences outside the listed changes" is the parity claim.

## 2. Inventory the hidden behavior

The parts that go missing in a rewrite are the ones no caller asks for by name:

- caches, memoized results, and incremental rebuilds
- buffer and connection reuse, warm-start or snapshot paths
- lazy loading and deferred work
- reservations and admission checks (disk space, memory, queue limits)
- timeouts, retry limits, rate limits, and their exact values
- locking and file placement (which lock lives where, per-user or shared)

List each one in the porting notes as ported, replaced, or dropped. Then time the
system's main operations against the original on the same workload. A Rust port that is
slower than C++ almost always lost one of these, not speed in the language.

## 3. One backend at a time

- While both implementations exist, exactly one serves each feature. Two live backends
  drift apart and double every fix.
- When a feature reaches parity, delete the old path in the same change set and keep the
  contract test as the guard.
- Don't port code nothing uses. A partial port with no consumer is untested by
  definition; freeze it and port it when something needs it.

## 4. Boundaries with the old runtime

- If the system embeds a C runtime that reports errors with `longjmp` (Lua, some
  image and compression libraries), Rust callbacks must not raise while they own
  values. Return a status, let the values drop, and raise from a C shim. Add a test
  that fails on any unreviewed raw raise.
- Panics must not unwind into C: catch them at each `extern "C"` entry point and convert
  them to the runtime's error mechanism.
- Build-system details are behavior too: exported symbols, library names, linked
  system libraries, and module entry-point names. Check that the old loader can still
  find and load the new artifact.

## 5. Verify in production shape

- Test with the feature set and data the product ships, not the defaults.
- Run the real binary end to end (boot, load, one real request) in addition to unit
  tests, and compare its observable result with the original's.
- Keep the old system available until the new one is proven, then remove it.
