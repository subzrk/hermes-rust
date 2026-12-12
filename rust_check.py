"""The ``rust_check`` tool: run cargo fmt, clippy, tests and docs on a crate or workspace and
return only the problems, grouped and capped, instead of thousands of lines of cargo output.

Diagnostics come from cargo's ``--message-format=json``; test results from libtest's or
nextest's summary lines. Nothing here needs a network connection beyond what cargo itself
does (fetching dependencies), and nothing is written outside cargo's own target directory.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

PLUGIN_DIR = Path(__file__).resolve().parent
LINTS_DIR = PLUGIN_DIR / "lints"

ALL_STEPS = ("fmt", "clippy", "test", "doc")
DEFAULT_STEPS = ("fmt", "clippy", "test")
DEFAULT_TIMEOUT = 1200
MAX_DIAGNOSTICS = 40
MAX_FAILED_TESTS = 20
TAIL_LINES = 25

# Where rustup and Homebrew put cargo when the Hermes process PATH lacks it.
_CARGO_FALLBACKS = (
    "~/.cargo/bin/cargo",
    "/opt/homebrew/opt/rustup/bin/cargo",
    "/opt/homebrew/bin/cargo",
    "/usr/local/bin/cargo",
)


def find_cargo() -> Optional[str]:
    found = shutil.which("cargo")
    if found:
        return found
    for candidate in _CARGO_FALLBACKS:
        path = Path(candidate).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def cargo_available() -> bool:
    return find_cargo() is not None


def _has_subcommand(cargo: str, name: str, env: Dict[str, str]) -> bool:
    try:
        proc = subprocess.run([cargo, name, "--version"], capture_output=True, text=True,
                              timeout=30, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def _feature_args(features: Any) -> List[str]:
    if features in (None, "", "all"):
        return ["--all-features"]
    if features == "default":
        return []
    if features == "none":
        return ["--no-default-features"]
    if isinstance(features, str):
        features = [f.strip() for f in features.split(",") if f.strip()]
    if isinstance(features, list) and features:
        return ["--features", ",".join(str(f) for f in features)]
    return ["--all-features"]


def _scope_args(package: Optional[str], workspace: bool) -> List[str]:
    if package:
        return ["-p", package]
    return ["--workspace"] if workspace else []


def _tail(text: str, lines: int = TAIL_LINES) -> str:
    rows = [r for r in text.splitlines() if r.strip()]
    return "\n".join(rows[-lines:])


def _run(cmd: Sequence[str], cwd: Path, env: Dict[str, str], timeout: int) -> Tuple[int, str, str, float, bool]:
    start = time.monotonic()
    try:
        proc = subprocess.run(list(cmd), cwd=str(cwd), env=env, capture_output=True, text=True,
                              timeout=timeout, errors="replace")
        return proc.returncode, proc.stdout, proc.stderr, time.monotonic() - start, False
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return -1, out, err, time.monotonic() - start, True


_ERROR_LINE = re.compile(
    r"(^error|\berror(\[E\d+\])?:|fatal error|failed to run custom build command|Caused by|"
    r"process didn't exit successfully|could not (compile|find)|cargo:warning=|^\s*-->|ld: |undefined)",
    re.I)


def error_summary(text: str, limit: int = 20) -> str:
    """The lines of a failed cargo run that say what broke, without build-script env dumps."""
    keep: List[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or not _ERROR_LINE.search(line):
            continue
        line = line.replace("cargo:warning=", "")
        if line.startswith("error occurred in cc-rs: command did not execute successfully"):
            line = line.split(":", 2)[0] + ": the C compiler failed (see above)"
        if len(line) > 300:
            line = line[:300] + " ..."
        if line not in keep:
            keep.append(line)
    return "\n".join(keep[:limit]) if keep else _tail(text)


def _relpath(path: str, root: Path) -> str:
    """Paths relative to the workspace root, which is also how cargo names files in diagnostics."""
    if not path or not Path(path).is_absolute():
        return path
    try:
        return str(Path(path).resolve().relative_to(root.resolve()))
    except (ValueError, OSError):
        return path


def workspace_root(cargo: str, start: Path, env: Dict[str, str]) -> Path:
    try:
        proc = subprocess.run([cargo, "locate-project", "--workspace", "--message-format", "plain"],
                              cwd=str(start), env=env, capture_output=True, text=True, timeout=60)
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip()).parent.resolve()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return start


def parse_compiler_messages(stdout: str, root: Path) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Split cargo JSON output into compiler diagnostics and the non-JSON lines (test output)."""
    diags: List[Dict[str, Any]] = []
    other: List[str] = []
    seen = set()
    for line in stdout.splitlines():
        if not line.startswith("{"):
            other.append(line)
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            other.append(line)
            continue
        if obj.get("reason") != "compiler-message":
            continue
        msg = obj.get("message") or {}
        level = msg.get("level")
        if level not in ("error", "warning"):
            continue
        text = (msg.get("message") or "").strip()
        spans = msg.get("spans") or []
        if not spans and re.match(r"^(\d+ warnings? emitted|aborting due to|could not compile)", text):
            continue
        span = next((s for s in spans if s.get("is_primary")), spans[0] if spans else {})
        code = msg.get("code") or {}
        code_str = code.get("code") if isinstance(code, dict) else code
        loc = ""
        if span:
            loc = f"{_relpath(span.get('file_name', ''), root)}:{span.get('line_start')}:{span.get('column_start')}"
        key = (level, code_str, loc, text)
        if key in seen:
            continue
        seen.add(key)
        entry: Dict[str, Any] = {"level": level, "message": text}
        if code_str:
            entry["code"] = code_str
        if loc:
            entry["at"] = loc
        label = span.get("label") if span else None
        if label:
            entry["label"] = label
        helps = [c.get("message", "").strip() for c in msg.get("children") or []
                 if c.get("level") == "help" and c.get("message")]
        if helps:
            entry["help"] = helps[0][:300]
        diags.append(entry)
    return diags, other


def summarize_diagnostics(diags: List[Dict[str, Any]], cap: int = MAX_DIAGNOSTICS) -> Dict[str, Any]:
    errors = [d for d in diags if d["level"] == "error"]
    warnings = [d for d in diags if d["level"] == "warning"]
    ordered = errors + warnings
    counts: Dict[str, int] = {}
    for d in diags:
        key = d.get("code") or d["level"]
        counts[key] = counts.get(key, 0) + 1
    out: Dict[str, Any] = {"errors": len(errors), "warnings": len(warnings), "diagnostics": ordered[:cap]}
    if len(ordered) > cap:
        out["omitted"] = len(ordered) - cap
    if counts:
        out["by_code"] = dict(sorted(counts.items(), key=lambda kv: -kv[1])[:15])
    return out


_LIBTEST_RESULT = re.compile(
    r"test result: (\w+)\. (\d+) passed; (\d+) failed; (\d+) ignored; (\d+) measured; (\d+) filtered out")
_NEXTEST_SUMMARY = re.compile(
    r"Summary \[\s*[\d.]+s\]\s+(\d+) tests? run: (\d+) passed(?:.*?, (\d+) failed)?(?:.*?, (\d+) skipped)?")


def parse_libtest(lines: List[str]) -> Dict[str, Any]:
    passed = failed = ignored = 0
    failures: List[Dict[str, str]] = []
    failed_names: List[str] = []
    current: Optional[str] = None
    buf: List[str] = []
    in_failures = False
    for line in lines:
        m = _LIBTEST_RESULT.search(line)
        if m:
            passed += int(m.group(2))
            failed += int(m.group(3))
            ignored += int(m.group(4))
            continue
        s = line.rstrip()
        if s.startswith("test ") and s.endswith(" ... FAILED"):
            name = s[5:-len(" ... FAILED")]
            if name not in failed_names:
                failed_names.append(name)
        if s == "failures:":
            in_failures = True
            continue
        if in_failures:
            m2 = re.match(r"^---- (.+) stdout ----$", s)
            if m2:
                if current:
                    failures.append({"test": current, "output": _tail("\n".join(buf), 12)})
                current, buf = m2.group(1), []
                continue
            if current is not None and not s.startswith("failures:"):
                if re.match(r"^\s{4}\S", s) and not buf:
                    continue
                buf.append(s)
    if current:
        failures.append({"test": current, "output": _tail("\n".join(buf), 12)})
    known = {f["test"] for f in failures}
    for name in failed_names:
        if name not in known:
            failures.append({"test": name, "output": ""})
    return {"passed": passed, "failed": failed, "ignored": ignored, "failures": failures[:MAX_FAILED_TESTS]}


_NEXTEST_FAIL = re.compile(
    r"^\s*(?:FAIL|SIGSEGV|SIGABRT|SIGBUS|SIGILL|TIMEOUT|ABORT|LEAK-FAIL)\s+\[[^\]]*\]\s+(?:\(\s*\d+/\d+\)\s+)?(.+?)\s*$")
_NEXTEST_SECTION = re.compile(r"^\s*(stdout|stderr|output)\s+─+\s*$")


def parse_nextest(text: str) -> Dict[str, Any]:
    """Counts from nextest's Summary line; each failure's output from the block it prints after it."""
    passed = failed = skipped = 0
    lines = text.splitlines()
    summary_at = None
    for idx, line in enumerate(lines):
        m = _NEXTEST_SUMMARY.search(line)
        if m:
            passed, failed, skipped = int(m.group(2)), int(m.group(3) or 0), int(m.group(4) or 0)
            summary_at = idx
    failures: List[Dict[str, str]] = []
    # The final report after Summary repeats each failure followed by its captured output.
    tail = lines[summary_at + 1:] if summary_at is not None else lines
    current: Optional[Dict[str, Any]] = None
    section = None
    for line in tail:
        m = _NEXTEST_FAIL.match(line)
        if m:
            current = {"test": m.group(1), "stdout": [], "stderr": []}
            failures.append(current)
            section = None
            continue
        if current is None:
            continue
        sm = _NEXTEST_SECTION.match(line)
        if sm:
            section = "stdout" if sm.group(1) == "stdout" else "stderr"
            continue
        if line.startswith("error:") or line.startswith("────"):
            current, section = None, None
            continue
        if section:
            current[section].append(line.strip())
    if summary_at is not None and not failures:  # older formats: failures only in the live list
        for line in lines[:summary_at]:
            m = _NEXTEST_FAIL.match(line)
            if m:
                failures.append({"test": m.group(1), "stdout": [], "stderr": []})
    out: List[Dict[str, str]] = []
    for f in failures:
        body = [l for l in f["stderr"] if l and not l.startswith("note: run with `RUST_BACKTRACE")]
        if not body:
            body = [l for l in f["stdout"] if l and not l.startswith(("running ", "test result:", "failures:"))]
        if f["test"] not in [o["test"] for o in out]:
            out.append({"test": f["test"], "output": _tail("\n".join(body), 12)})
    return {"passed": passed, "failed": failed, "ignored": skipped, "failures": out[:MAX_FAILED_TESTS]}


def _fmt_step(cargo: str, root: Path, env, timeout, scope: List[str], fix: bool, shown: Path) -> Dict[str, Any]:
    if fix:
        cmd = [cargo, "fmt", *(["--all"] if "--workspace" in scope else scope)]
    else:
        cmd = [cargo, "fmt", *(["--all"] if "--workspace" in scope else scope), "--", "--check", "-l"]
    code, out, err, secs, timed_out = _run(cmd, root, env, timeout)
    res: Dict[str, Any] = {"step": "fmt", "seconds": round(secs, 1)}
    if timed_out:
        return {**res, "ok": False, "error": f"timed out after {timeout}s"}
    if fix:
        res["ok"] = code == 0
        res["note"] = "formatted in place" if code == 0 else error_summary(err)
        return res
    files = sorted({_relpath(l.strip(), shown) for l in out.splitlines() if l.strip().endswith(".rs")})
    res["ok"] = code == 0
    if files:
        res["unformatted_files"] = files[:50]
        res["hint"] = "run rust_check with fix_fmt=true, or cargo fmt"
    elif code != 0:
        res["error"] = error_summary(err or out)
    return res


def _clippy_step(cargo, root, env, timeout, scope, feats, clippy_args, shown) -> Dict[str, Any]:
    lint_args = list(clippy_args) if clippy_args else []
    cmd = [cargo, "clippy", *scope, "--all-targets", *feats, "--message-format=json", "--",
           "-D", "warnings", *lint_args]
    code, out, err, secs, timed_out = _run(cmd, root, env, timeout)
    res: Dict[str, Any] = {"step": "clippy", "seconds": round(secs, 1)}
    if timed_out:
        return {**res, "ok": False, "error": f"timed out after {timeout}s"}
    diags, _ = parse_compiler_messages(out, shown)
    res.update(summarize_diagnostics(diags))
    res["ok"] = code == 0
    if code != 0 and not diags:
        res["error"] = error_summary(err)
    return res


def _test_step(cargo, root, env, timeout, scope, feats, test_filter, nextest, shown) -> Dict[str, Any]:
    res: Dict[str, Any] = {"step": "test"}
    filt = [test_filter] if test_filter else []
    if nextest:
        # --cargo-message-format json forwards cargo's build messages to stdout as JSON;
        # test results stay human-readable on stderr (nextest's JSON output is experimental).
        cmd = [cargo, "nextest", "run", *scope, *feats, "--cargo-message-format", "json", "--no-fail-fast",
               "--failure-output", "final", "--success-output", "never", *filt]
        code, out, err, secs, timed_out = _run(cmd, root, env, timeout)
        res["runner"] = "nextest"
    else:
        cmd = [cargo, "test", *scope, *feats, "--message-format=json", "--no-fail-fast", "--", *filt]
        code, out, err, secs, timed_out = _run(cmd, root, env, timeout)
        res["runner"] = "cargo test"
    res["seconds"] = round(secs, 1)
    if timed_out:
        return {**res, "ok": False, "error": f"timed out after {timeout}s", "tail": _tail(out + "\n" + err)}
    diags, other = parse_compiler_messages(out, shown)
    build_errors = [d for d in diags if d["level"] == "error"]
    if build_errors:
        res.update({"ok": False, "build_failed": True, **summarize_diagnostics(build_errors)})
        return res
    if nextest:
        results = parse_nextest(err + "\n" + "\n".join(other))
        if not filt:
            # nextest skips doctests; run them separately so the result covers them too.
            dcode, dout, derr, dsecs, dto = _run([cargo, "test", *scope, *feats, "--doc", "--no-fail-fast"],
                                                 root, env, timeout)
            res["seconds"] = round(secs + dsecs, 1)
            doc = parse_libtest(dout.splitlines())
            if dcode != 0 and "no library targets found" not in derr and not doc["failed"]:
                if dto or (doc["passed"] == 0 and "error" in derr):
                    results["failures"].append({"test": "doctests", "output": _tail(derr, 12)})
                    results["failed"] += 1
            results["passed"] += doc["passed"]
            results["failed"] += doc["failed"]
            results["ignored"] += doc["ignored"]
            results["failures"].extend(doc["failures"])
            code = code or (dcode if doc["failed"] else 0)
    else:
        results = parse_libtest(other + err.splitlines())
    res.update(results)
    res["ok"] = code == 0 and results["failed"] == 0
    if code != 0 and results["failed"] == 0 and not results["failures"]:
        res["error"] = error_summary(err or "\n".join(other))
        if results["passed"] == 0:
            res["build_failed"] = True
    return res


def _doc_step(cargo, root, env, timeout, scope, feats, shown) -> Dict[str, Any]:
    denv = dict(env)
    denv["RUSTDOCFLAGS"] = (denv.get("RUSTDOCFLAGS", "") + " -D warnings").strip()
    cmd = [cargo, "doc", *scope, *feats, "--no-deps", "--message-format=json"]
    code, out, err, secs, timed_out = _run(cmd, root, denv, timeout)
    res: Dict[str, Any] = {"step": "doc", "seconds": round(secs, 1)}
    if timed_out:
        return {**res, "ok": False, "error": f"timed out after {timeout}s"}
    diags, _ = parse_compiler_messages(out, shown)
    res.update(summarize_diagnostics(diags))
    res["ok"] = code == 0
    if code != 0 and not diags:
        res["error"] = error_summary(err)
    return res


def _has_lints_table(root: Path) -> Optional[bool]:
    """True when the crate or its workspace configures lints, False when not, None without a manifest."""
    found = False
    for d in [root, *root.parents]:
        manifest = d / "Cargo.toml"
        if not manifest.is_file():
            continue
        found = True
        text = manifest.read_text(errors="replace")
        if re.search(r"^\[(workspace\.)?lints[.\]]", text, re.M):
            return True
        if re.search(r"^\[workspace\]", text, re.M):
            return False
    return False if found else None


def rust_check(args: Dict[str, Any]) -> Dict[str, Any]:
    raw_path = args.get("path")
    if not raw_path:
        return {"error": "path is required: the crate or workspace directory (or a file inside it)"}
    root = Path(str(raw_path)).expanduser()
    if root.is_file():
        root = root.parent
    if not root.is_dir():
        return {"error": f"not a directory: {root}"}
    root = root.resolve()
    if not any((d / "Cargo.toml").is_file() for d in [root, *root.parents]):
        return {"error": f"no Cargo.toml at or above {root}"}

    cargo = find_cargo()
    if not cargo:
        return {"error": "cargo not found on PATH or in ~/.cargo/bin; install Rust with rustup"}

    steps = args.get("steps") or list(DEFAULT_STEPS)
    if isinstance(steps, str):
        steps = [s.strip() for s in steps.split(",") if s.strip()]
    bad = [s for s in steps if s not in ALL_STEPS]
    if bad:
        return {"error": f"unknown steps {bad}; choose from {list(ALL_STEPS)}"}

    try:
        timeout = max(30, min(int(args.get("timeout") or DEFAULT_TIMEOUT), 3600))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT

    env = dict(os.environ)
    env.setdefault("CARGO_TERM_COLOR", "never")
    env["CARGO_TERM_COLOR"] = "never"
    # cargo finds subcommands (cargo-nextest, cargo-mutants) on PATH; a GUI-started agent
    # process often lacks the rustup and Homebrew directories.
    path_dirs = env.get("PATH", "").split(os.pathsep)
    for extra in (str(Path(cargo).parent), str(Path("~/.cargo/bin").expanduser()), "/opt/homebrew/bin"):
        if extra not in path_dirs and Path(extra).is_dir():
            path_dirs.append(extra)
    env["PATH"] = os.pathsep.join(d for d in path_dirs if d)
    extra_env = args.get("env") or {}
    if not isinstance(extra_env, dict):
        return {"error": "env must be an object of NAME: value strings"}
    for k, v in extra_env.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k)):
            return {"error": f"invalid env name {k!r}"}
        env[str(k)] = str(v)

    shown = workspace_root(cargo, root, env)

    # Default: the whole workspace from its root, only that crate from a member directory.
    want_ws = args.get("workspace")
    if want_ws is None:
        want_ws = shown == root
    scope = _scope_args(args.get("package"), bool(want_ws) and not args.get("package"))
    feats = _feature_args(args.get("features"))
    clippy_args = args.get("clippy_args") or []
    if isinstance(clippy_args, str):
        clippy_args = clippy_args.split()

    runner = args.get("test_runner") or "auto"
    nextest = runner == "nextest" or (runner == "auto" and _has_subcommand(cargo, "nextest", env))
    if runner == "nextest" and not _has_subcommand(cargo, "nextest", env):
        return {"error": "test_runner=nextest but cargo-nextest is not installed"}

    results: List[Dict[str, Any]] = []
    for step in ALL_STEPS:
        if step not in steps:
            continue
        if step == "fmt":
            results.append(_fmt_step(cargo, root, env, timeout, scope, bool(args.get("fix_fmt")), shown))
        elif step == "clippy":
            results.append(_clippy_step(cargo, root, env, timeout, scope, feats, clippy_args, shown))
        elif step == "test":
            results.append(_test_step(cargo, root, env, timeout, scope, feats, args.get("test_filter"), nextest, shown))
        elif step == "doc":
            results.append(_doc_step(cargo, root, env, timeout, scope, feats, shown))
        if args.get("stop_on_failure") and not results[-1].get("ok"):
            break

    out: Dict[str, Any] = {
        "ok": all(r.get("ok") for r in results),
        "path": str(root),
        "paths_relative_to": str(shown),
        "features": " ".join(feats) or "default",
        "steps": results,
    }
    lints = _has_lints_table(root)
    if lints is False:
        out["lints_note"] = (f"no [lints] table in Cargo.toml; a tested drop-in set is at {LINTS_DIR}/lints.toml "
                             f"and {LINTS_DIR}/clippy.toml (apply only if the user agrees)")
    return out


SCHEMA = {
    "name": "rust_check",
    "description": (
        "Run cargo fmt --check, clippy (-D warnings, all targets) and tests (and optionally cargo doc) on a Rust "
        "crate or workspace in one call. Returns only the problems: file:line diagnostics with lint codes, "
        "failing test names with their panic output, and pass/fail counts. Uses cargo-nextest when installed "
        "(doctests still run). Defaults to --all-features. Runs build scripts like "
        "cargo does. Use after every Rust change instead of raw cargo output."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Crate or workspace directory, or a file inside it."},
            "steps": {"type": "array", "items": {"type": "string", "enum": list(ALL_STEPS)},
                      "description": "Steps to run, in fixed order fmt, clippy, test, doc. Default fmt, clippy, test."},
            "features": {"description": "'all' (default), 'default', 'none', or a list of feature names.",
                         "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
            "package": {"type": "string", "description": "Limit to one workspace package (-p)."},
            "workspace": {"type": "boolean", "description": "Check every workspace member. Default: true at the workspace root, false in a member crate's directory."},
            "test_filter": {"type": "string", "description": "Only run tests whose name contains this."},
            "test_runner": {"type": "string", "enum": ["auto", "nextest", "cargo"],
                            "description": "auto (default) uses nextest when installed."},
            "clippy_args": {"type": "array", "items": {"type": "string"},
                            "description": "Extra lint flags after --, e.g. [\"-W\", \"clippy::pedantic\"]."},
            "fix_fmt": {"type": "boolean", "description": "Run cargo fmt to fix formatting instead of checking."},
            "env": {"type": "object", "additionalProperties": {"type": "string"},
                    "description": "Extra environment variables for cargo (e.g. library paths a build script needs)."},
            "stop_on_failure": {"type": "boolean", "description": "Skip the remaining steps after a failure."},
            "timeout": {"type": "integer", "description": "Seconds per step (default 1200, max 3600)."},
        },
        "required": ["path"],
        "additionalProperties": False,
    },
}


def handler(args: Optional[Dict[str, Any]] = None, **_kwargs: Any) -> str:
    try:
        result = rust_check(args or {})
    except Exception as exc:  # a tool must answer, never raise into the agent loop
        result = {"error": f"rust_check failed: {type(exc).__name__}: {exc}"}
    return json.dumps(result, ensure_ascii=False)
