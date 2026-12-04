#!/usr/bin/env python3

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / ".github" / "repository-settings-policy.json"
SECURITY_MD_PATH = ROOT / "SECURITY.md"
CLASSIFICATIONS = {"required", "conditional", "advisory/hygiene"}
READBACKS = {"repository-api", "ruleset-api", "manual-readback"}

ACCEPTANCE_CRITICAL_SECURITY_CONTROL_IDS = {
    "actions.default_workflow_permissions",
    "actions.can_approve_pull_request_reviews",
    "actions.fork_pull_request_policy",
    "actions.event_policy.label_automation",
    "actions.event_policy.retired_failure_triage",
    "security.dependency_graph",
    "security.dependabot_alerts",
    "security.dependabot_security_updates",
    "security.secret_scanning",
    "security.secret_scanning_push_protection",
    "security.private_vulnerability_reporting",
}

LOW_PRIVILEGE_OMITTED_REPOSITORY_CONTROLS = {
    "repository.allow_squash_merge",
    "repository.allow_merge_commit",
    "repository.allow_rebase_merge",
    "repository.delete_branch_on_merge",
    "repository.allow_update_branch",
    "repository.squash_merge_commit_title",
    "repository.squash_merge_commit_message",
}


class RepositorySettingsPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))

    def test_top_level_shape_is_strict(self) -> None:
        self.assertEqual(set(self.policy), {"schema_version", "repository", "ruleset_id", "controls"})
        self.assertEqual(self.policy["schema_version"], 1)
        self.assertEqual(self.policy["repository"], "luceat-lux-vestra/oxide-batch-workloads")
        self.assertIsInstance(self.policy["ruleset_id"], int)
        self.assertGreater(self.policy["ruleset_id"], 0)

    def test_controls_have_unique_machine_ids_and_supported_metadata(self) -> None:
        controls = self.policy["controls"]
        self.assertIsInstance(controls, list)
        self.assertTrue(controls)
        ids = []
        for control in controls:
            self.assertIsInstance(control, dict)
            self.assertTrue({"id", "classification", "readback", "expected"} <= set(control))
            self.assertTrue(set(control) <= {"id", "classification", "readback", "expected", "rationale"})
            self.assertIsInstance(control["id"], str)
            self.assertTrue(control["id"])
            self.assertIn(control["classification"], CLASSIFICATIONS)
            self.assertIn(control["readback"], READBACKS)
            if "rationale" in control:
                self.assertIsInstance(control["rationale"], str)
                self.assertTrue(control["rationale"].strip())
            ids.append(control["id"])
        self.assertEqual(len(ids), len(set(ids)))

    def test_manual_readback_is_explicit_not_disguised_as_automated(self) -> None:
        manual = [c for c in self.policy["controls"] if c["readback"] == "manual-readback"]
        self.assertTrue(manual)
        for control in manual:
            self.assertIn(control["classification"], CLASSIFICATIONS)

    def test_low_privilege_omitted_repository_fields_stay_manual_readback(self) -> None:
        controls = {c["id"]: c for c in self.policy["controls"]}
        for control_id in LOW_PRIVILEGE_OMITTED_REPOSITORY_CONTROLS:
            with self.subTest(control=control_id):
                control = controls[control_id]
                self.assertEqual(control["readback"], "manual-readback")
                self.assertIn("33726136040", control.get("rationale", ""))

    def test_repository_api_controls_are_safe_low_privilege_reads(self) -> None:
        automated_repository_ids = {
            c["id"] for c in self.policy["controls"] if c["readback"] == "repository-api"
        }
        self.assertTrue(
            automated_repository_ids.isdisjoint(LOW_PRIVILEGE_OMITTED_REPOSITORY_CONTROLS)
        )
        self.assertTrue(
            {"repository.visibility", "repository.default_branch", "repository.web_commit_signoff_required"}
            <= automated_repository_ids
        )

    def test_required_checks_bind_the_declared_merge_gate_producer(self) -> None:
        control = next(c for c in self.policy["controls"] if c["id"] == "ruleset.required_status_checks")
        self.assertEqual(control["expected"], [{"context": "Merge Gate", "integration_id": 15368}])

    def test_zero_approval_policy_does_not_claim_extra_approval_as_effective(self) -> None:
        approvals = next(c for c in self.policy["controls"] if c["id"] == "ruleset.required_approving_review_count")
        unattributed = next(c for c in self.policy["controls"] if c["id"] == "ruleset.require_extra_approval_for_unattributed_changes")
        self.assertEqual(approvals["expected"], 0)
        self.assertEqual(approvals["classification"], "conditional")
        self.assertFalse(unattributed["expected"])
        self.assertEqual(unattributed["classification"], "conditional")

    def test_signed_commit_requirement_is_not_silently_asserted(self) -> None:
        signed = next(c for c in self.policy["controls"] if c["id"] == "security.signed_commits")
        self.assertEqual(signed["classification"], "conditional")
        self.assertFalse(signed["expected"])
        self.assertEqual(signed["readback"], "ruleset-api")

    def test_acceptance_critical_security_controls_are_all_present(self) -> None:
        ids = {c["id"] for c in self.policy["controls"]}
        missing = ACCEPTANCE_CRITICAL_SECURITY_CONTROL_IDS - ids
        self.assertFalse(missing, f"acceptance-critical controls missing from policy: {missing}")

    def test_actions_event_policy_surface_is_explicit_and_retirement_is_fail_closed(self) -> None:
        controls = {c["id"]: c for c in self.policy["controls"]}

        label_policy = controls["actions.event_policy.label_automation"]
        self.assertEqual(label_policy["readback"], "manual-readback")
        self.assertEqual(label_policy["classification"], "required")
        self.assertEqual(
            label_policy["expected"],
            {
                "policy_id": 5161,
                "enforcement": "active",
                "workflow_path": ".github/workflows/label-automation.yml",
                "allowed_events": ["issues", "pull_request_target", "workflow_dispatch"],
            },
        )
        self.assertIn("#126", label_policy.get("rationale", ""))
        self.assertIn("Administration: write", label_policy.get("rationale", ""))

        retired_policy = controls["actions.event_policy.retired_failure_triage"]
        self.assertEqual(retired_policy["readback"], "manual-readback")
        self.assertEqual(retired_policy["classification"], "required")
        self.assertEqual(retired_policy["expected"], {"policy_id": 5160, "state": "absent"})
        self.assertIn("#147", retired_policy.get("rationale", ""))
        self.assertIn("must be absent", retired_policy.get("rationale", ""))

    def test_exact_native_identity_scope_and_producer_contract(self) -> None:
        controls = {c["id"]: c for c in self.policy["controls"]}
        expected = {
            "repository.full_name": "luceat-lux-vestra/oxide-batch-workloads",
            "ruleset.id": self.policy["ruleset_id"],
            "ruleset.name": "Protect main",
            "ruleset.source": self.policy["repository"],
            "ruleset.source_type": "Repository",
            "ruleset.target": "branch",
            "ruleset.ref_include": ["~DEFAULT_BRANCH"],
            "ruleset.ref_exclude": [],
            "ruleset.rule_types": ["deletion", "non_fast_forward", "pull_request", "required_linear_history", "required_status_checks"],
            "ruleset.required_reviewers": [],
            "ruleset.dismiss_stale_reviews_on_push": True,
            "ruleset.require_code_owner_review": False,
            "ruleset.require_last_push_approval": False,
            "ruleset.strict_required_status_checks": False,
            "ruleset.do_not_enforce_on_create": False,
            "ruleset.bypass_actors": [],
        }
        for key, value in expected.items():
            with self.subTest(control=key):
                self.assertIs(type(controls[key]["expected"]), type(value))
                self.assertEqual(controls[key]["expected"], value)

    def test_bypass_is_required_but_write_authority_readback_is_manual(self) -> None:
        control = next(c for c in self.policy["controls"] if c["id"] == "ruleset.bypass_actors")
        self.assertEqual(control["classification"], "required")
        self.assertEqual(control["expected"], [])
        self.assertEqual(control["readback"], "manual-readback")
        self.assertIn("ruleset write access", control["rationale"])
        self.assertIn("47271158689", control["rationale"])
        self.assertIn("#get-a-repository-ruleset", control["rationale"])

    def test_codeql_desired_state_is_manual_not_claimed_live(self) -> None:
        controls = {c["id"]: c for c in self.policy["controls"]}
        default = controls["security.codeql_default_setup"]
        self.assertEqual(default["expected"], "not-configured")
        self.assertEqual(default["readback"], "manual-readback")
        self.assertIn("unverified", default["rationale"])
        languages = controls["security.code_scanning_languages"]
        self.assertEqual(languages["readback"], "manual-readback")
        self.assertCountEqual(languages["expected"], ["actions", "python", "java-kotlin", "rust"])
        self.assertIn("advanced", languages["rationale"])
        workflow = (ROOT / ".github/workflows/codeql.yml").read_text(encoding="utf-8")
        self.assertIn("language: [actions, python, rust, java-kotlin]", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("schedule:", workflow)

    def test_pvr_expected_state_is_not_contradicted_by_security_md(self) -> None:
        control = next(c for c in self.policy["controls"] if c["id"] == "security.private_vulnerability_reporting")
        security_md = SECURITY_MD_PATH.read_text(encoding="utf-8")
        if control["expected"] is True:
            self.assertIn("Private Vulnerability Reporting", security_md)
            self.assertNotIn("when it is enabled", security_md.lower())


if __name__ == "__main__":
    unittest.main()
