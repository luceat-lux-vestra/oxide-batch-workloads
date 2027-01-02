"""Regression controls for one automatic protected-main workload/seed execution."""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import final_cache_scope

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
PREFIX = "workloads-final-csv-postgres-sccache-v1-linux-arm64-"


def section(text, start, end):
    return text.split(start, 1)[1].split(end, 1)[0]


def automatic_route(ci, manual, main):
    """Exact automatic route invariant; separate explicit recovery is intentional."""
    header = manual.split("\njobs:", 1)[0]
    assert "  push:" not in header, "duplicate automatic full CSV contract on main"
    assert "  pull_request:" not in header
    assert "  workflow_run:" not in header
    assert "  workflow_dispatch:" in header
    assert "  push:" not in ci.split("\njobs:", 1)[0]
    assert "  workflow_call:" in ci.split("\njobs:", 1)[0]
    assert "  push:\n    branches: [main]" in main.split("\njobs:", 1)[0]
    assert "  pull_request:" not in main.split("\njobs:", 1)[0]
    assert "  workflow_run:" not in main.split("\njobs:", 1)[0]
    assert main.count("uses: $/.github/workflows/ci.yml") == 1
    assert "  workflow_dispatch:" in ci
    shard = section(ci, "\n  ci-shard:\n", "\n  # Fans out only")
    assert shard.count("./ci/validate ci") == 1
    assert "./ci/validate" not in main


class ScopeTests(unittest.TestCase):
    def test_seed_paths_independent_expected_set(self):
        expected = (
            b"csv-postgres/Cargo.toml", b"csv-postgres/Cargo.lock",
            b"csv-postgres/.cargo/config.toml", b"csv-postgres/.cargo/nested/config",
            b"csv-postgres/rust-toolchain", b"csv-postgres/rust-toolchain.toml",
            b"csv-postgres/ci/validate", b"csv-postgres/ci/prepare",
            b"csv-postgres/ci/cache-inputs", b".cargo/config.toml", b"rust-toolchain",
            b"rust-toolchain.toml", b".github/workflows/ci.yml",
            b".github/workflows/main-ci.yml", b".github/workflows/sccache-final-main-producer.yml",
            b".github/scripts/compiler_cache_retention.py",
            b".github/scripts/final_cache_scope.py", b".github/scripts/final_cache_receipt.py",
        )
        for path in expected:
            with self.subTest(path=path):
                self.assertTrue(final_cache_scope.selects(path + b"\0"))
        excluded = (
            b"csv-postgres/src/main.rs", b"csv-postgres/tests/restart.rs",
            b"postgres-postgres/Cargo.lock", b"README.md", b"docs/benchmark.md",
            b".github/workflows/governance-checks.yml",
            b".github/scripts/test-compiler-cache-retention.py",
            b".github/scripts/test-cache-producer-guards.py",
            b"csv-postgres/.cargo-not-config", b"unrelated\ncsv-postgres/Cargo.lock",
        )
        for path in excluded:
            with self.subTest(path=path):
                self.assertFalse(final_cache_scope.selects(path + b"\0"))
        self.assertFalse(final_cache_scope.selects(b""))
        with self.assertRaises(ValueError):
            final_cache_scope.selects(b"csv-postgres/Cargo.lock")
        self.assertTrue(final_cache_scope.selects(b"README.md\0csv-postgres/Cargo.lock\0"))

    def test_actual_git_changed_paths_and_authority(self):
        with tempfile.TemporaryDirectory() as location:
            root = Path(location)
            env = dict(os.environ, GIT_AUTHOR_NAME="CI fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                       GIT_COMMITTER_NAME="CI fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")
            def git(*args):
                return subprocess.run(
                    ["git", "-C", str(root), *args], env=env, check=True,
                    capture_output=True, text=True,
                ).stdout.strip()

            def commit(message):
                git("add", "-A")
                git("-c", "commit.gpgsign=false", "commit", "-qm", message)
                return git("rev-parse", "HEAD")

            def classify(before, head, **overrides):
                settings = {
                    "GITHUB_EVENT_NAME": "push",
                    "GITHUB_REF": "refs/heads/main",
                    "GITHUB_SHA": head,
                }
                settings.update(overrides)
                with patch.dict(os.environ, settings), patch.object(
                    final_cache_scope, "git", side_effect=lambda *args: subprocess.run(
                        ["git", "-C", str(root), *args], check=True, capture_output=True,
                    ).stdout
                ):
                    return final_cache_scope.classify(before, head)

            git("init", "-q")
            (root / "csv-postgres").mkdir()
            lock = root / "csv-postgres/Cargo.lock"
            lock.write_text("original")
            base = commit("base")
            (root / "README.md").write_text("docs")
            (root / "unrelated\ncsv-postgres").mkdir()
            (root / "unrelated\ncsv-postgres/Cargo.lock").write_text("not a seed")
            docs = commit("docs")
            self.assertFalse(classify(base, docs))
            lock.write_text("new")
            dependency = commit("dependency")
            self.assertTrue(classify(docs, dependency))
            self.assertTrue(classify(base, dependency))
            lock.rename(root / "renamed-lock")
            renamed = commit("rename")
            self.assertTrue(classify(dependency, renamed))
            self.assertTrue(classify("0" * 40, renamed))
            self.assertTrue(classify("f" * 40, renamed))
            self.assertTrue(classify("invalid", renamed))
            self.assertFalse(classify(renamed, renamed))
            with self.assertRaises(ValueError):
                classify(dependency, renamed, GITHUB_EVENT_NAME="pull_request")
            with self.assertRaises(ValueError):
                classify(dependency, renamed, GITHUB_REF="refs/heads/other")
            with self.assertRaises(ValueError):
                classify(dependency, renamed, GITHUB_SHA=dependency)
            with self.assertRaises(ValueError):
                classify(base, dependency)  # another checkout HEAD


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ci = (WORKFLOWS / "ci.yml").read_text()
        cls.manual = (WORKFLOWS / "sccache-final-main-producer.yml").read_text()
        cls.shard = section(cls.ci, "\n  ci-shard:\n", "\n  # Fans out only")
        cls.main = (WORKFLOWS / "main-ci.yml").read_text()
        cls.retention = cls.main.split("\n  retain:\n", 1)[1]

    def test_single_automatic_contract(self):
        automatic_route(self.ci, self.manual, self.main)
        self.assertEqual(self.manual.count("./ci/validate ci"), 1)
        with self.assertRaisesRegex(AssertionError, "duplicate automatic"):
            automatic_route(self.ci, self.manual.replace("  workflow_dispatch:", "  push:\n  workflow_dispatch:"), self.main)
        self.assertIn("test \"$GITHUB_REF\" = \"refs/heads/$DEFAULT_BRANCH\"", self.manual)
        self.assertIn("github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'", self.manual)
        self.assertIn('test "$(git rev-parse HEAD)" = "$EXPECTED_SHA"', self.manual)

    def test_authority_and_identity(self):
        self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/main' && github.event.repository.default_branch == 'main'",
                      self.ci)
        self.assertIn("final_cache_seed: ${{ steps.final-cache-seed.outputs.required }}", self.ci)
        self.assertIn("test \"$DEFAULT_BRANCH\" = main", self.shard)
        self.assertIn("test \"$BASE_SHA\" = \"$GITHUB_SHA\"", self.shard)
        # Both current automatic and manual recovery must hash the same
        # environment/toolchain material; the cache family is not expanded.
        args = lambda text: section(text, '          env_hash="$(\n', '          )"')
        self.assertEqual(args(self.shard), args(self.manual))
        self.assertIn('family="' + PREFIX + '$env_hash"', self.shard)
        self.assertIn('if [[ "$SEED_REQUIRED" == true ]]; then echo "$family-"; fi', self.shard)
        self.assertIn("outputs.restore_keys", self.shard)
        self.assertIn('test "$(uname -m)" = aarch64', self.shard)

    def test_consumer_has_no_write(self):
        restore = section(self.shard, "Enable restore-only Final", "      - name: Zero Final")
        self.assertIn("needs.discover.outputs.final_cache_seed != 'true'", restore)
        self.assertIn("SCCACHE_LOCAL_RW_MODE=READ_ONLY", restore)
        self.assertIn("outputs.cache-matched-key != ''", restore)
        self.assertIn("outputs.cache-matched-key == ''", restore)
        self.assertIn("No compatible protected-main", restore)
        health = section(self.shard, "Verify restore-only Final", "      - name: Verify writable Final")
        for guard in ("read_errors != 0", "write_errors != rust_misses", "successful_writes != 0", "rust_hits <= 0"):
            self.assertIn(guard, health)
        self.assertNotIn("actions: write", self.ci)

    def test_writer_contract_pass_health_then_save_receipt(self):
        writer = section(self.shard, "Enable writable Final", "      - name: Enable restore-only")
        for required in ("matrix.name == 'csv-postgres'", "final_cache_seed == 'true'",
                         "github.event_name == 'push'", "github.ref == 'refs/heads/main'",
                         "SCCACHE_CACHE_SIZE=768M", "CARGO_INCREMENTAL=0", "rm -rf target"):
            self.assertIn(required, writer)
        health = section(self.shard, "Verify writable Final", "      - name: Stop Final")
        self.assertIn("steps.contract.outputs.exit_code == '0'", health)
        actual = health.split("          PY", 1)[0].split("          python3 -", 1)[1]
        expected = self.manual.split("Verify Final compiler-cache health", 1)[1].split(
            "          PY", 1)[0].split("          python3 -", 1)[1]
        self.assertEqual(actual, expected)  # exact health check, no relaxed write errors
        save = section(self.shard, "Save qualified exact", "      - name: Upload qualified protected-main")
        for required in ("github.event_name == 'push'", "github.ref == 'refs/heads/main'",
                         "steps.final-cache-health.outcome == 'success'",
                         "steps.contract.outputs.exit_code == '0'",
                         "steps.restore-final-sccache.outputs.cache-hit != 'true'",
                         "steps.save-final-sccache.outcome == 'success'"):
            self.assertIn(required, save)
        self.assertLess(self.shard.index("./ci/validate ci"), self.shard.index("Save qualified exact"))

    def test_retention_authority_is_separate(self):
        self.assertIn("actions: write", self.retention)
        for guard in ("github.event_name == 'push'",
                      "github.ref == 'refs/heads/main'",
                      "github.event.repository.default_branch == 'main'",
                      "needs.validate.outputs.final_cache_seed != 'false'",
                      'test "$SEED_REQUIRED" = true',
                      'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"'):
            self.assertIn(guard, self.retention)
        self.assertIn("value: ${{ jobs.discover.outputs.final_cache_seed }}", self.ci)
        self.assertIn("final-cache-key-${{ github.run_id }}-${{ github.run_attempt }}", self.retention)
        self.assertIn("persist-credentials: false", self.retention)
        self.assertIn("run: python3 .github/scripts/compiler_cache_retention.py", self.retention)
        self.assertNotIn("./ci/validate", self.retention)
        self.assertNotIn("actions: write", self.ci)
        self.assertIn("final-cache-key-${{ github.run_id }}-${{ github.run_attempt }}", self.shard)
        gate = self.ci.split("\n  merge-gate:\n", 1)[1].split("\n    steps:", 1)[0]
        self.assertNotIn("retain", gate)

    def test_actual_receipt_cli_accept_and_reject(self):
        head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
        key = PREFIX + "a" * 64 + "-" + "b" * 64 + "-" + head
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            receipt = tmp / "decision.txt"
            output = tmp / "output"
            script = str(ROOT / ".github/scripts/final_cache_receipt.py")

            def invoke(mode, *args, sha=head, run_id="123", attempt="4"):
                return subprocess.run(
                    ["python3", script, mode, "--sha", sha, "--run-id", run_id,
                     "--attempt", attempt, "--file", str(receipt), *args],
                    capture_output=True,
                    check=False,
                )

            sealed = invoke("record", "--key", key)
            self.assertEqual(sealed.returncode, 0)
            valid = receipt.read_bytes()
            output.write_text("")
            self.assertEqual(invoke("verify", "--github-output", str(output)).returncode, 0)
            self.assertEqual(output.read_text(), f"key={key}\n")
            self.assertNotEqual(invoke("record", "--key", "none").returncode, 0)

            for malformed in (b"", valid + b"extra", valid + b"\n", valid[:-1],
                              valid[:20] + b"\x00" + valid[20:],
                              valid.replace(b"v1:", b"v2:", 1),
                              valid.replace(key.encode(), (key[:-1] + "X").encode()),
                              valid + b"x" * 600):
                with self.subTest(length=len(malformed)):
                    receipt.write_bytes(malformed)
                    output.write_text("")
                    self.assertNotEqual(invoke("verify", "--github-output", str(output)).returncode, 0)
                    self.assertEqual(output.read_text(), "")
            receipt.write_bytes(valid)
            for override in ({"sha": "f" * 40}, {"run_id": "124"}, {"attempt": "5"}, {"run_id": "bad"}):
                output.write_text("")
                self.assertNotEqual(invoke("verify", "--github-output", str(output), **override).returncode, 0)
                self.assertEqual(output.read_text(), "")
            receipt.unlink()
            output.write_text("")
            self.assertNotEqual(invoke("verify", "--github-output", str(output)).returncode, 0)
            other = tmp / "other"
            other.write_bytes(valid)
            receipt.symlink_to(other)
            self.assertNotEqual(invoke("verify", "--github-output", str(output)).returncode, 0)
            self.assertEqual(output.read_text(), "")


if __name__ == "__main__":
    unittest.main()
