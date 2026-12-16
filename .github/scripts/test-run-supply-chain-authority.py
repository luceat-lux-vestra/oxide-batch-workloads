#!/usr/bin/env python3

import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import textwrap
import unittest

MODULE_PATH = pathlib.Path(__file__).with_name("run-supply-chain-authority.py")
SPEC = importlib.util.spec_from_file_location("run_supply_chain_authority", MODULE_PATH)
assert SPEC and SPEC.loader
authority = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(authority)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


class DiscoveryContractTests(unittest.TestCase):
    def test_parses_non_empty_unique_names(self) -> None:
        payload = json.dumps({"include": [{"name": "alpha"}, {"name": "beta"}]})
        self.assertEqual(authority.parse_discovery_json(payload), ["alpha", "beta"])

    def test_rejects_empty_or_malformed_projection(self) -> None:
        for payload in (
            "{}",
            json.dumps({"include": []}),
            json.dumps({"include": [{"path": "alpha"}]}),
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(authority.SupplyChainAuthorityError):
                    authority.parse_discovery_json(payload)

    def test_rejects_duplicate_names(self) -> None:
        payload = json.dumps({"include": [{"name": "alpha"}, {"name": "alpha"}]})
        with self.assertRaisesRegex(authority.SupplyChainAuthorityError, "duplicate"):
            authority.parse_discovery_json(payload)

    def test_rejects_discovery_registry_mismatch(self) -> None:
        with self.assertRaisesRegex(authority.SupplyChainAuthorityError, "mismatch"):
            authority.verify_discovery_names(["alpha", "beta"], ["alpha", "gamma"])

    def test_real_repository_projection_matches_canonical_registry(self) -> None:
        canonical = authority.canonical_real_workloads(REPO_ROOT)
        payload = json.dumps({"include": [{"name": name} for name in canonical]})
        self.assertEqual(authority.verify_discovery_contract(REPO_ROOT, payload), canonical)
        self.assertNotIn("fixture-heterogeneous", canonical)


class RunAllTests(unittest.TestCase):
    def test_runs_every_workload_and_accumulates_failures(self) -> None:
        calls: list[str] = []

        def scan(name: str) -> int:
            calls.append(name)
            return 7 if name == "beta" else 0

        failures = authority.run_all(["alpha", "beta", "gamma"], scan)
        self.assertEqual(calls, ["alpha", "beta", "gamma"])
        self.assertEqual(failures, ["beta: validator exited with code 7"])

    def test_converts_validator_errors_and_continues(self) -> None:
        calls: list[str] = []

        def scan(name: str) -> int:
            calls.append(name)
            if name == "alpha":
                raise authority.sc.SupplyChainError("broken registry subject")
            return 0

        failures = authority.run_all(["alpha", "beta"], scan)
        self.assertEqual(calls, ["alpha", "beta"])
        self.assertEqual(failures, ["alpha: broken registry subject"])


class WorkflowIsolationTests(unittest.TestCase):
    """Exercise the actual CI wiring and the unchanged final verdict program."""

    @classmethod
    def setUpClass(cls) -> None:
        workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        parts = re.split(r"(?m)^  ([a-z][a-z0-9-]*):\n", workflow.split("\njobs:\n", 1)[1])
        cls.jobs = dict(zip(parts[1::2], parts[2::2], strict=True))
        cls.workflow = workflow

    def test_supply_chain_is_the_only_live_pr_authority(self) -> None:
        discover = self.jobs["discover"]
        supply = self.jobs["supply-chain"]
        for script in (
            "test-validate-supply-chain.py",
            "test-run-supply-chain-authority.py",
            "test-supply-chain-policy.py",
            "run-supply-chain-authority.py",
        ):
            command = f"python3 .github/scripts/{script}"
            self.assertNotIn(command, discover)
            self.assertIn(command, supply)
            self.assertEqual(self.workflow.count(command), 1, script)
        self.assertNotIn("tool: cargo-deny", discover)
        self.assertEqual(self.workflow.count("tool: cargo-deny"), 1)
        for tool in ("cargo", "cargo-deny", "git"):
            self.assertIn(f"command -v {tool}\n", supply)
        self.assertIn("python3 .github/scripts/discover-supply-chain-workloads.py", discover)
        self.assertIn("    needs: discover\n", supply)
        self.assertIn("github.event.pull_request.draft == false", supply)
        self.assertNotIn("continue-on-error:", supply)
        for job in ("ci-shard", "msrv-shard", "workloads-ci", "workloads-msrv"):
            needs = re.search(r"(?m)^    needs: (.+)$", self.jobs[job])
            self.assertIsNotNone(needs, job)
            self.assertNotIn("supply-chain", needs.group(1), job)

    def gate(self, supply_result, *, event="pull_request"):
        gate = self.jobs["merge-gate"]
        self.assertIn("    if: always() && (github.event.action != 'labeled' || github.event.label.name == 'run-full-e2e')\n", gate)
        marker = "          python3 - <<'PY'\n"
        program = textwrap.dedent(gate.split(marker, 1)[1].split("\n          PY", 1)[0])
        dependencies = re.findall(r"(?m)^      - ([a-z][a-z0-9-]*)$", gate.split("    if: always()", 1)[0])
        self.assertIn("supply-chain", dependencies)
        needs = {job: {"result": "success"} for job in dependencies}
        outputs = {
            "jberet_clean": "false",
            "jberet_crash": "false",
            "pr4_semantic": "false",
            "governance": "false",
            "codeql_runtime_classification_outcome": "success",
            "codeql_runtime_required": "false",
        }
        needs["discover"]["outputs"] = outputs
        for job in ("jberet-clean-qualification", "jberet-crash-qualification",
                    "pr4-semantic-qualification", "repository-governance-policy",
                    "codeql-runtime"):
            needs[job]["result"] = "skipped"
        if event == "workflow_dispatch":
            needs["dependency-review"]["result"] = "skipped"
        if supply_result is None:
            del needs["supply-chain"]
        else:
            needs["supply-chain"]["result"] = supply_result
        return subprocess.run(
            [sys.executable, "-c", program],
            env={**os.environ, "NEEDS_JSON": json.dumps(needs),
                 "GITHUB_EVENT_NAME": event, "PR_DRAFT": "false"},
            capture_output=True, text=True, check=False, timeout=10,
        )

    def test_merge_gate_requires_supply_chain_success(self) -> None:
        for event in ("pull_request", "workflow_dispatch"):
            with self.subTest(event=event):
                passed = self.gate("success", event=event)
                self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)
                for outcome in ("failure", "cancelled", "skipped", None):
                    with self.subTest(outcome=outcome):
                        failed = self.gate(outcome, event=event)
                        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
                        self.assertIn("supply-chain: expected success", failed.stdout)


if __name__ == "__main__":
    unittest.main()
