#!/usr/bin/env python3

import importlib.util
import pathlib
import tempfile
import unittest

MODULE_PATH = pathlib.Path(__file__).resolve().parent / "validate-workflow-security.py"
SPEC = importlib.util.spec_from_file_location("validate_workflow_security", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class ActionPinValidationTests(unittest.TestCase):
    def write_workflow(self, root: pathlib.Path, uses_values: list[str]) -> None:
        workflows = root / ".github" / "workflows"
        workflows.mkdir(parents=True)
        lines = [
            "name: fixture",
            "on: workflow_dispatch",
            "jobs:",
            "  fixture:",
            "    runs-on: ubuntu-latest",
            "    steps:",
        ]
        for value in uses_values:
            lines.append(f"      - uses: {value}")
        (workflows / "fixture.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_same_repository_references_are_local(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            self.write_workflow(
                root,
                [
                    "./.github/actions/local-action",
                    "$/.github/workflows/local-workflow.yml",
                ],
            )
            MODULE.validate_action_pins(root)

    def test_unpinned_external_action_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            self.write_workflow(root, ["actions/checkout"])
            with self.assertRaisesRegex(
                MODULE.WorkflowSecurityError,
                "external action has no immutable ref",
            ):
                MODULE.validate_action_pins(root)

    def test_external_tag_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            self.write_workflow(root, ["actions/checkout@v4"])
            with self.assertRaisesRegex(
                MODULE.WorkflowSecurityError,
                "external action ref is not a full SHA",
            ):
                MODULE.validate_action_pins(root)

    def test_external_full_sha_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            self.write_workflow(root, ["actions/checkout@" + "a" * 40])
            MODULE.validate_action_pins(root)


class CargoUpdaterOwnershipTests(unittest.TestCase):
    def test_actual_registered_roots(self):
        MODULE.validate_registered_cargo_updaters()

    def test_exact_campaign_scope_and_native_roots(self):
        import json

        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / ".github").mkdir()
            (root / "work").mkdir()
            (root / "workloads.json").write_text(json.dumps({
                "workloads": [{"path": "work"}],
                "fixtures": [{"path": "fixture"}],
            }), encoding="utf-8")
            (root / "work/Cargo.toml").write_text('[dependencies]\noxide-batch = "=0.6.0"\n')
            lock = root / "work/Cargo.lock"
            lock.write_text("version = 4\n" + "".join(
                '\n[[package]]\nname = "' + name + '"\nversion = "0.6.0"\n'
                'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
                'checksum = "' + "a" * 64 + '"\n'
                for name in ("oxide-batch", "oxide-batch-core")))
            types = ["version-update:semver-major", "version-update:semver-minor",
                     "version-update:semver-patch"]
            rules = [{"dependency-name": name, "update-types": types}
                     for name in ("oxide-batch", "oxide-batch-core")]
            owner = {"strategy": "REVIEWED_FREEZE", "revisit": {"constraint": "EVIDENCE"},
                     "source_paths": [".github/dependabot.yml", "workloads.json",
                                      "work/Cargo.toml", "work/Cargo.lock",
                                      ".github/scripts/validate-oxidebatch-provenance.py"],
                     "provenance": {"ecosystem": "cargo", "directory": "/work",
                                    "restrictions": {"ignore": rules}}}
            policy = root / ".github/dependency-update-policy.json"
            def write_policy(entries):
                policy.write_text(json.dumps({"entries": entries}), encoding="utf-8")
            write_policy([owner])
            work = {"package-ecosystem": "cargo", "directory": "/work",
                    "schedule": {"interval": "weekly"}, "ignore": rules}
            fixture = {"package-ecosystem": "cargo", "directory": "/fixture",
                       "schedule": {"interval": "weekly"}}
            config = root / ".github/dependabot.yml"
            def validate(entries):
                config.write_text(json.dumps({"version": 2, "updates": entries}), encoding="utf-8")
                MODULE.validate_registered_cargo_updaters(root)
            validate([work, fixture])
            for entries, expected in (
                ([work], "missing native Cargo updater"),
                ([work, work, fixture], "duplicate Cargo updater"),
                ([work, dict(fixture, **{"open-pull-requests-limit": 0})], "disabled"),
                ([dict(work, ignore=[{"dependency-name": "*"}]), fixture], "blanket Cargo ignore"),
                ([dict(work, ignore=[{"dependency-name": "oxide-batch*"}]), fixture], "exact graph"),
                ([dict(work, ignore=rules[:1]), fixture], "exact graph"),
                ([dict(work, ignore=rules + [{"dependency-name": "serde", "update-types": types}]), fixture], "exact graph"),
                ([dict(work, ignore=[{"dependency-name": x["dependency-name"]} for x in rules]), fixture], "version-only scope"),
                ([work, dict(fixture, ignore=rules)], "exact graph"),
                ([dict(work, **{"allow": [{"dependency-name": "serde"}]}), fixture], "exact graph"),
            ):
                with self.assertRaisesRegex(MODULE.WorkflowSecurityError, expected):
                    validate(entries)
            for entries, expected in (
                ([], "missing exact Cargo restriction owner"),
                ([owner, owner], "duplicate or stale Cargo restriction owner"),
                ([dict(owner, provenance=dict(owner["provenance"], directory="/stale"))], "duplicate or stale"),
                ([dict(owner, source_paths=[".github/dependabot.yml"])], "invalid exact"),
            ):
                write_policy(entries)
                with self.assertRaisesRegex(MODULE.WorkflowSecurityError, expected):
                    validate([work, fixture])
            write_policy([owner])
            grouped = dict(work, directories=["/work", "/fixture"])
            del grouped["directory"]
            with self.assertRaisesRegex(MODULE.WorkflowSecurityError, "exact graph"):
                validate([grouped])
            with self.assertRaisesRegex(MODULE.WorkflowSecurityError, "explicit canonical"):
                validate([dict(grouped, directories=["/work", "/*"])])
            with self.assertRaisesRegex(MODULE.WorkflowSecurityError, "unambiguous directory"):
                validate([dict(grouped, directory="/work")])
            single = dict(work, directories=["/work"])
            del single["directory"]
            validate([single, fixture])
            original = lock.read_text()
            lock.write_text(original.replace("registry+https://github.com/rust-lang/crates.io-index", "git+https://invalid.example"))
            with self.assertRaisesRegex(MODULE.WorkflowSecurityError, "invalid published campaign graph"):
                validate([work, fixture])
            lock.write_text(original + '\n[[package]]\nname = "oxide-batch-core"\nversion = "0.6.1"\n')
            with self.assertRaisesRegex(MODULE.WorkflowSecurityError, "ambiguous first-party campaign graph"):
                validate([work, fixture])
            lock.write_text(original)
            validate([work, fixture])


if __name__ == "__main__":
    unittest.main()
