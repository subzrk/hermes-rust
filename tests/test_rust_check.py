"""Tests for rust_check.py: parsers on recorded output, and one end-to-end run on a small
crate with deliberate problems (skipped without cargo)."""

from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rust_check", REPO_ROOT / "rust_check.py")
rc = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(rc)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text))


class ParserTests(unittest.TestCase):
    def test_compiler_messages_dedup_and_skip_summaries(self):
        root = Path(tempfile.gettempdir()) / "crate"
        msg = {"reason": "compiler-message", "message": {
            "level": "warning", "message": "unused variable: `x`",
            "code": {"code": "unused_variables"},
            "spans": [{"file_name": str(root / "src" / "lib.rs"), "line_start": 3, "column_start": 9,
                       "is_primary": True, "label": "help: prefix it with an underscore"}],
            "children": []}}
        summary = {"reason": "compiler-message", "message": {
            "level": "warning", "message": "1 warning emitted", "spans": [], "children": []}}
        stdout = "\n".join([json.dumps(msg), json.dumps(msg), json.dumps(summary), "running 1 test"])
        diags, other = rc.parse_compiler_messages(stdout, root)
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["at"], "src/lib.rs:3:9")
        self.assertEqual(diags[0]["code"], "unused_variables")
        self.assertEqual(other, ["running 1 test"])

    def test_summary_caps_and_orders_errors_first(self):
        diags = [{"level": "warning", "message": f"w{i}", "code": "dead_code"} for i in range(50)]
        diags.append({"level": "error", "message": "boom", "code": "E0308"})
        out = rc.summarize_diagnostics(diags, cap=10)
        self.assertEqual(out["errors"], 1)
        self.assertEqual(out["diagnostics"][0]["code"], "E0308")
        self.assertEqual(out["omitted"], 41)
        self.assertEqual(out["by_code"]["dead_code"], 50)

    def test_libtest_failures(self):
        text = textwrap.dedent("""\
            running 2 tests
            test tests::good ... ok
            test tests::bad ... FAILED

            failures:

            ---- tests::bad stdout ----
            thread 'tests::bad' panicked at src/lib.rs:9:9:
            assertion `left == right` failed
              left: 1
             right: 2

            failures:
                tests::bad

            test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
            """)
        out = rc.parse_libtest(text.splitlines())
        self.assertEqual((out["passed"], out["failed"]), (1, 1))
        self.assertEqual(out["failures"][0]["test"], "tests::bad")
        self.assertIn("left: 1", out["failures"][0]["output"])

    def test_nextest_summary(self):
        # Recorded from cargo-nextest 0.9.152 (stderr).
        text = textwrap.dedent("""\
            ────────────
             Nextest run ID 353696c2 with nextest profile: default
                Starting 2 tests across 1 binary
                    PASS [   0.019s] (1/2) demo tests::good
                    FAIL [   0.019s] (2/2) demo tests::bad
            ────────────
                 Summary [   0.021s] 2 tests run: 1 passed, 1 failed, 0 skipped
                    FAIL [   0.019s] (2/2) demo tests::bad
              stdout ───

                running 1 test
                test tests::bad ... FAILED

                test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 1 filtered out; finished in 0.00s

              stderr ───

                thread 'tests::bad' (4479018) panicked at src/lib.rs:23:9:
                assertion `left == right` failed: deliberate failure
                  left: 2
                 right: 5
                note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace

            error: test run failed
            """)
        out = rc.parse_nextest(text)
        self.assertEqual((out["passed"], out["failed"]), (1, 1))
        self.assertEqual(len(out["failures"]), 1)
        self.assertEqual(out["failures"][0]["test"], "demo tests::bad")
        self.assertIn("deliberate failure", out["failures"][0]["output"])
        self.assertNotIn("RUST_BACKTRACE", out["failures"][0]["output"])

    def test_feature_args(self):
        self.assertEqual(rc._feature_args(None), ["--all-features"])
        self.assertEqual(rc._feature_args("default"), [])
        self.assertEqual(rc._feature_args("none"), ["--no-default-features"])
        self.assertEqual(rc._feature_args(["a", "b"]), ["--features", "a,b"])

    def test_bad_input(self):
        self.assertIn("error", rc.rust_check({}))
        self.assertIn("error", rc.rust_check({"path": "/nonexistent/dir"}))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("no Cargo.toml", rc.rust_check({"path": tmp})["error"])
            self.assertIn("unknown steps", rc.rust_check({"path": str(REPO_ROOT / "lints" / "check"),
                                                          "steps": ["build"]})["error"])
            self.assertIn("invalid env name", rc.rust_check({"path": str(REPO_ROOT / "lints" / "check"),
                                                             "env": {"A B": "x"}})["error"])

    def test_handler_returns_json(self):
        self.assertIn("error", json.loads(rc.handler({})))


BROKEN_LIB = '''\
/// Adds one.
///
/// ```
/// assert_eq!(demo::add_one(1), 3);
/// ```
pub fn add_one(x: u32) -> u32 { x + 1 }

pub fn longest(v: &Vec<String>) -> usize {
    v.iter().map(|s| s.len()).max().unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn good() {
        assert_eq!(add_one(1), 2);
    }

    #[test]
    fn bad() {
        assert_eq!(add_one(1), 5, "deliberate failure");
    }
}
'''


@unittest.skipUnless(rc.find_cargo(), "cargo not installed")
class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rust-check-test."))
        write(self.tmp / "Cargo.toml", """\
            [package]
            name = "demo"
            version = "0.1.0"
            edition = "2021"

            [features]
            extra = []
            """)
        write(self.tmp / "src" / "lib.rs", BROKEN_LIB)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def step(self, result, name):
        return next(s for s in result["steps"] if s["step"] == name)

    def test_reports_each_problem(self):
        result = rc.rust_check({"path": str(self.tmp), "test_runner": "cargo"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["features"], "--all-features")

        fmt = self.step(result, "fmt")
        self.assertFalse(fmt["ok"])
        self.assertEqual(fmt["unformatted_files"], ["src/lib.rs"])

        clippy = self.step(result, "clippy")
        self.assertFalse(clippy["ok"])
        codes = {d.get("code") for d in clippy["diagnostics"]}
        self.assertIn("clippy::ptr_arg", codes)
        self.assertTrue(any(d["at"].startswith("src/lib.rs:8") for d in clippy["diagnostics"]))

        test = self.step(result, "test")
        self.assertFalse(test["ok"])
        self.assertEqual(test["failed"], 2)  # the unit test and the doctest
        names = [f["test"] for f in test["failures"]]
        self.assertIn("tests::bad", names)
        self.assertTrue(any("deliberate failure" in f["output"] for f in test["failures"]))

        self.assertIn("lints_note", result)

    def test_fix_fmt_then_clean_after_fixes(self):
        fixed = BROKEN_LIB.replace("&Vec<String>", "&[String]").replace("3);", "2);") \
            .replace("add_one(1), 5,", "add_one(1), 2,")
        write(self.tmp / "src" / "lib.rs", fixed)
        write(self.tmp / "Cargo.toml", (self.tmp / "Cargo.toml").read_text() + "\n[lints.rust]\nunsafe_code = \"deny\"\n")
        self.assertTrue(rc.rust_check({"path": str(self.tmp), "steps": ["fmt"], "fix_fmt": True})["ok"])
        result = rc.rust_check({"path": str(self.tmp / "src" / "lib.rs"), "steps": ["fmt", "clippy", "test", "doc"],
                                "test_runner": "cargo"})
        self.assertTrue(result["ok"], json.dumps(result, indent=1))
        test = self.step(result, "test")
        self.assertEqual((test["passed"], test["failed"]), (3, 0))
        self.assertNotIn("lints_note", result)

    def test_member_dir_checks_only_that_crate(self):
        ws = self.tmp / "ws"
        write(ws / "Cargo.toml", '[workspace]\nmembers = ["a", "b"]\nresolver = "2"\n')
        for name, body in (("a", "pub fn ok() -> u32 {\n    1\n}\n"), ("b", "pub fn f() -> u32 { \"no\" }\n")):
            write(ws / name / "Cargo.toml", f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n')
            write(ws / name / "src" / "lib.rs", body)
        member = rc.rust_check({"path": str(ws / "a"), "steps": ["clippy"]})
        self.assertTrue(member["ok"], json.dumps(member, indent=1))
        whole = rc.rust_check({"path": str(ws), "steps": ["clippy"]})
        self.assertFalse(whole["ok"])
        self.assertTrue(self.step(whole, "clippy")["diagnostics"][0]["at"].startswith("b/src/lib.rs:1"))

    @unittest.skipUnless(shutil.which("cargo-nextest"), "cargo-nextest not installed")
    def test_nextest_reports_like_cargo_test(self):
        by_runner = {}
        for runner in ("nextest", "cargo"):
            result = rc.rust_check({"path": str(self.tmp), "steps": ["test"], "test_runner": runner})
            by_runner[runner] = self.step(result, "test")
        nextest, cargo = by_runner["nextest"], by_runner["cargo"]
        self.assertEqual(nextest["runner"], "nextest")
        self.assertEqual((nextest["passed"], nextest["failed"]), (cargo["passed"], cargo["failed"]))
        self.assertEqual((nextest["passed"], nextest["failed"]), (1, 2))  # good; bad and the doctest fail
        names = " ".join(f["test"] for f in nextest["failures"])
        self.assertIn("tests::bad", names)
        self.assertTrue(any("deliberate failure" in f["output"] for f in nextest["failures"]),
                        json.dumps(nextest, indent=1))

    def test_build_script_failure_is_summarized(self):
        write(self.tmp / "build.rs", 'fn main() {\n    for i in 0..40 { println!("FOO_{i} = None"); }\n'
                                     '    println!("cargo:warning=fatal error: \'yaml.h\' file not found");\n'
                                     '    std::process::exit(1);\n}\n')
        result = rc.rust_check({"path": str(self.tmp), "steps": ["clippy", "test"], "test_runner": "cargo"})
        for name in ("clippy", "test"):
            step = self.step(result, name)
            self.assertFalse(step["ok"])
            self.assertIn("yaml.h", step["error"])
            self.assertNotIn("FOO_", step["error"])
        self.assertTrue(self.step(result, "test")["build_failed"])

    def test_build_error_is_reported_as_diagnostic(self):
        write(self.tmp / "src" / "lib.rs", "pub fn f() -> u32 { \"no\" }\n")
        result = rc.rust_check({"path": str(self.tmp), "steps": ["test"], "test_runner": "cargo"})
        test = self.step(result, "test")
        self.assertTrue(test["build_failed"])
        self.assertEqual(test["diagnostics"][0]["code"], "E0308")


if __name__ == "__main__":
    unittest.main()
