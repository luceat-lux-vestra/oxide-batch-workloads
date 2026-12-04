#!/usr/bin/env python3

import argparse
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / ".github" / "repository-settings-policy.json"
LABELS_PATH = ROOT / ".github" / "labels.json"


def load_reconciler():
    path = ROOT / ".github" / "scripts" / "reconcile-labels.py"
    spec = importlib.util.spec_from_file_location("hardening_drift_label_reconciler", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


RECONCILER = load_reconciler()


class ApiFailure(RuntimeError):
    pass


class GitHubReadClient:
    def __init__(self, repository, token):
        self.repository = repository
        self.base = f"https://api.github.com/repos/{repository}"
        self.headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "oxide-batch-workloads-hardening-drift-audit",
        }

    def get(self, path):
        request = urllib.request.Request(self.base + path, headers=self.headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
                return json.loads(body) if body else None
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, UnicodeError, json.JSONDecodeError) as exc:
            raise ApiFailure(f"GET {path} failed: {exc}") from exc

    def get_all(self, path):
        page = 1
        result = []
        while True:
            separator = "&" if "?" in path else "?"
            items = self.get(f"{path}{separator}per_page=100&page={page}")
            if not isinstance(items, list):
                raise ApiFailure(f"GET {path} returned non-list pagination payload")
            result.extend(items)
            if len(items) < 100:
                return result
            page += 1

    def pr_paths(self, number):
        return [entry["filename"] for entry in self.get_all(f"/pulls/{number}/files")]


def command(command):
    return subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def finding(control, details):
    return {"control": control, "details": details}


def run_canonical_checks(run=command):
    checks = [
        ("workload-registry", [sys.executable, ".github/scripts/validate-workload-registry.py"]),
        ("oxidebatch-provenance", [sys.executable, ".github/scripts/validate-oxidebatch-provenance.py"]),
        ("evidence-contract", [sys.executable, ".github/scripts/validate-evidence.py"]),
        ("label-taxonomy", [sys.executable, ".github/scripts/validate-label-taxonomy.py"]),
        ("workflow-security", [sys.executable, ".github/scripts/validate-workflow-security.py"]),
        ("workflow-scanners", ["bash", ".github/scripts/check-actions-security.sh"]),
    ]
    findings = []
    for control, argv in checks:
        completed = run(argv)
        if completed.returncode != 0:
            findings.append(finding(control, completed.stdout.strip() or f"exit {completed.returncode}"))

    with tempfile.TemporaryDirectory() as temp_dir:
        output = pathlib.Path(temp_dir) / "supply-chain.json"
        supply = run([
            sys.executable,
            ".github/scripts/run-scheduled-supply-chain-audit.py",
            "--output",
            str(output),
        ])
        try:
            supply_result = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return findings, [finding("supply-chain", f"cannot read canonical supply-chain audit result: {exc}; output={supply.stdout}")]
    classification = supply_result.get("classification")
    if classification == "policy-finding":
        findings.append(finding("supply-chain", supply_result.get("details", "confirmed supply-chain policy finding")))
        return findings, []
    if classification == "infrastructure-failure":
        return findings, [finding("supply-chain", supply_result.get("details", "supply-chain infrastructure failure"))]
    if classification != "clean" or supply.returncode != 0:
        return findings, [finding("supply-chain", f"unexpected canonical supply-chain result: {supply_result!r}")]
    return findings, []


def required_field(value, key, kind, location):
    if not isinstance(value, dict) or key not in value:
        raise ApiFailure(f"{location} omitted required field {key!r}")
    actual = value[key]
    if type(actual) is not kind:
        raise ApiFailure(f"{location}.{key} has malformed type {type(actual).__name__}")
    return actual


def unique_strings(value, location):
    if any(type(item) is not str or not item for item in value):
        raise ApiFailure(f"{location} must contain nonempty strings")
    if len(set(value)) != len(value):
        raise ApiFailure(f"{location} contains duplicate entries")
    return sorted(value)


def rules_by_type(ruleset):
    entries = required_field(ruleset, "rules", list, "ruleset")
    result = {}
    for entry in entries:
        kind = required_field(entry, "type", str, "ruleset.rules[]")
        if not kind or kind in result:
            raise ApiFailure(f"invalid or duplicate ruleset rule type {kind!r}")
        result[kind] = entry
    return result


def status_checks(parameters):
    entries = required_field(parameters, "required_status_checks", list, "required_status_checks.parameters")
    contexts = set()
    result = []
    for entry in entries:
        context = required_field(entry, "context", str, "required_status_checks[]")
        if not context or context in contexts:
            raise ApiFailure(f"invalid or duplicate required status context {context!r}")
        contexts.add(context)
        if "integration_id" not in entry:
            raise ApiFailure(f"required status {context!r} omitted integration_id")
        integration = entry["integration_id"]
        if integration is not None and (type(integration) is not int or integration <= 0):
            raise ApiFailure(f"required status {context!r} has malformed integration_id")
        result.append({"context": context, "integration_id": integration})
    return sorted(result, key=lambda entry: entry["context"])


def actual_ruleset_value(control_id, ruleset):
    rules = rules_by_type(ruleset)
    identity = {
        "ruleset.id": ("id", int),
        "ruleset.name": ("name", str),
        "ruleset.source": ("source", str),
        "ruleset.source_type": ("source_type", str),
        "ruleset.target": ("target", str),
        "ruleset.enforcement": ("enforcement", str),
    }
    if control_id in identity:
        key, kind = identity[control_id]
        return required_field(ruleset, key, kind, "ruleset")
    if control_id in {"ruleset.ref_include", "ruleset.ref_exclude"}:
        conditions = required_field(ruleset, "conditions", dict, "ruleset")
        names = required_field(conditions, "ref_name", dict, "ruleset.conditions")
        field = control_id.removeprefix("ruleset.ref_")
        return unique_strings(required_field(names, field, list, "ruleset.conditions.ref_name"), field)
    if control_id == "ruleset.rule_types":
        return sorted(rules)
    presence = {
        "ruleset.deletion_protection": "deletion",
        "ruleset.non_fast_forward_protection": "non_fast_forward",
        "ruleset.required_linear_history": "required_linear_history",
        "ruleset.pull_request_required": "pull_request",
        "security.signed_commits": "required_signatures",
    }
    if control_id in presence:
        return presence[control_id] in rules
    pull_request_fields = {
        "ruleset.allowed_merge_methods": ("allowed_merge_methods", list),
        "ruleset.review_thread_resolution": ("required_review_thread_resolution", bool),
        "ruleset.required_approving_review_count": ("required_approving_review_count", int),
        "ruleset.require_extra_approval_for_unattributed_changes": ("require_extra_approval_for_unattributed_changes", bool),
        "ruleset.dismiss_stale_reviews_on_push": ("dismiss_stale_reviews_on_push", bool),
        "ruleset.required_reviewers": ("required_reviewers", list),
        "ruleset.require_code_owner_review": ("require_code_owner_review", bool),
        "ruleset.require_last_push_approval": ("require_last_push_approval", bool),
    }
    if control_id in pull_request_fields:
        if "pull_request" not in rules:
            return None  # Valid absent rule is drift; rule inventory also detects it.
        parameters = required_field(rules["pull_request"], "parameters", dict, "pull_request")
        key, kind = pull_request_fields[control_id]
        value = required_field(parameters, key, kind, "pull_request.parameters")
        if key == "allowed_merge_methods":
            return unique_strings(value, key)
        if key == "required_reviewers" and any(not isinstance(item, dict) for item in value):
            raise ApiFailure("required_reviewers contains malformed entries")
        return value
    status_fields = {
        "ruleset.strict_required_status_checks": "strict_required_status_checks_policy",
        "ruleset.do_not_enforce_on_create": "do_not_enforce_on_create",
    }
    if control_id in status_fields or control_id == "ruleset.required_status_checks":
        if "required_status_checks" not in rules:
            return None
        parameters = required_field(rules["required_status_checks"], "parameters", dict, "required_status_checks")
        if control_id == "ruleset.required_status_checks":
            return status_checks(parameters)
        return required_field(parameters, status_fields[control_id], bool, "required_status_checks.parameters")
    if control_id == "ruleset.bypass_actors":
        actors = required_field(ruleset, "bypass_actors", list, "ruleset")
        for actor in actors:
            location = "ruleset.bypass_actors[]"
            actor_type = required_field(actor, "actor_type", str, location)
            bypass_mode = required_field(actor, "bypass_mode", str, location)
            if not actor_type.strip() or not bypass_mode.strip():
                raise ApiFailure(f"{location} contains an empty actor_type or bypass_mode")
            if "actor_id" not in actor:
                raise ApiFailure(f"{location} omitted required field 'actor_id'")
            actor_id = actor["actor_id"]
            if actor_id is not None and (type(actor_id) is not int or actor_id <= 0):
                raise ApiFailure(f"{location}.actor_id has malformed value")
        return actors
    raise KeyError(control_id)


def actual_repository_value(control_id, repository, client):
    mapping = {
        "repository.full_name": "full_name",
        "repository.visibility": "visibility",
        "repository.default_branch": "default_branch",
        "repository.allow_squash_merge": "allow_squash_merge",
        "repository.allow_merge_commit": "allow_merge_commit",
        "repository.allow_rebase_merge": "allow_rebase_merge",
        "repository.delete_branch_on_merge": "delete_branch_on_merge",
        "repository.allow_update_branch": "allow_update_branch",
        "repository.squash_merge_commit_title": "squash_merge_commit_title",
        "repository.squash_merge_commit_message": "squash_merge_commit_message",
        "repository.web_commit_signoff_required": "web_commit_signoff_required",
    }
    if control_id in mapping:
        key = mapping[control_id]
        if not isinstance(repository, dict) or key not in repository:
            raise ApiFailure(
                f"repository readback omitted field {key!r} required by automated control {control_id!r}"
            )
        return repository[key]
    if control_id == "security.dependency_graph":
        sbom = client.get("/dependency-graph/sbom")
        if not isinstance(sbom, dict) or not isinstance(sbom.get("sbom"), dict):
            raise ApiFailure("dependency-graph/sbom returned a malformed or incomplete readback payload")
        return True
    if control_id == "security.private_vulnerability_reporting":
        value = client.get("/private-vulnerability-reporting")
        if not isinstance(value, dict) or "enabled" not in value:
            raise ApiFailure("private-vulnerability-reporting returned a malformed or incomplete readback payload")
        return required_field(value, "enabled", bool, "private-vulnerability-reporting")
    raise KeyError(control_id)


def typed_equal(expected, actual):
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, list):
        return len(expected) == len(actual) and all(typed_equal(a, b) for a, b in zip(expected, actual))
    if isinstance(expected, dict):
        return expected.keys() == actual.keys() and all(typed_equal(value, actual[key]) for key, value in expected.items())
    return expected == actual


def compare_expected(control_id, expected, actual):
    if actual is None and control_id.startswith("ruleset."):
        return False  # A well-formed absent rule is policy drift.
    if type(expected) is not type(actual):
        raise ApiFailure(f"{control_id} returned malformed type {type(actual).__name__}, expected {type(expected).__name__}")
    if control_id in {"ruleset.ref_include", "ruleset.ref_exclude", "ruleset.rule_types", "ruleset.allowed_merge_methods"}:
        return typed_equal(sorted(expected), actual)
    if control_id == "ruleset.required_status_checks":
        return typed_equal(sorted(expected, key=lambda item: item["context"]), actual)
    return typed_equal(expected, actual)


def run_live_policy_checks(client, policy):
    repository = client.get("")
    ruleset = client.get(f"/rulesets/{policy['ruleset_id']}")
    if not isinstance(repository, dict) or not isinstance(ruleset, dict):
        raise ApiFailure("repository or ruleset readback is not an object")
    rules_by_type(ruleset)
    findings = []
    manual = []
    for control in policy["controls"]:
        control_id = control["id"]
        readback = control["readback"]
        if readback == "manual-readback":
            manual.append({"id": control_id, "classification": control["classification"], "expected": control["expected"]})
            # GitHub projects bypass_actors out of responses without ruleset
            # write access. Only this documented manual control has optional
            # observation; absence is not an empty list or a verified PASS.
            if control_id != "ruleset.bypass_actors" or "bypass_actors" not in ruleset:
                continue
            actual = actual_ruleset_value(control_id, ruleset)
            if not compare_expected(control_id, control["expected"], actual):
                findings.append(finding(control_id, f"expected {control['expected']!r}, live readback {actual!r}"))
            continue
        try:
            if readback == "repository-api":
                actual = actual_repository_value(control_id, repository, client)
            elif readback == "ruleset-api":
                actual = actual_ruleset_value(control_id, ruleset)
            else:
                raise KeyError(f"unsupported readback {readback}")
        except KeyError as exc:
            raise ApiFailure(f"canonical policy control has no implemented readback: {control_id}: {exc}") from exc
        if not compare_expected(control_id, control["expected"], actual):
            findings.append(finding(control_id, f"expected {control['expected']!r}, live readback {actual!r}"))
    return findings, manual


def run_live_label_checks(client):
    taxonomy = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
    expected = {entry["name"]: entry for entry in taxonomy["labels"]}
    live = {entry["name"]: entry for entry in client.get_all("/labels")}
    findings = []
    for name, wanted in expected.items():
        actual = live.get(name)
        if actual is None:
            findings.append(finding("managed-labels", f"canonical label missing from repository: {name}"))
            continue
        live_shape = {
            "name": actual.get("name"),
            "color": str(actual.get("color", "")).lower(),
            "description": actual.get("description") or "",
        }
        wanted_shape = {"name": wanted["name"], "color": wanted["color"].lower(), "description": wanted["description"]}
        if live_shape != wanted_shape:
            findings.append(finding("managed-labels", f"label {name} metadata drift: expected {wanted_shape!r}, live {live_shape!r}"))
    return findings


def run_live_label_automation_checks(client):
    try:
        policy = RECONCILER.load_policy()
        items = client.get_all("/issues?state=open")
        findings = []
        for item in items:
            current = RECONCILER.labels_from_item(item)
            desired = RECONCILER.classify_item(item, policy, client)
            if len(current) != len(desired) or set(current) != set(desired):
                findings.append(
                    finding(
                        "label-automation",
                        f"open item #{item.get('number')} is not reconciled: live {current!r}, canonical {desired!r}",
                    )
                )
        return findings
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError, KeyError) as exc:
        raise ApiFailure(f"label automation readback failed: {exc}") from exc


def result(classification, policy_findings, infrastructure_failures, manual_readback):
    return {
        "schema_version": 1,
        "classification": classification,
        "policy_findings": policy_findings,
        "infrastructure_failures": infrastructure_failures,
        "manual_readback": manual_readback,
    }


def classify(policy_findings, infrastructure_failures):
    if infrastructure_failures:
        return "infrastructure-failure"
    if policy_findings:
        return "policy-drift"
    return "clean"


def run_audit(client, run=command):
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    policy_findings, infrastructure = run_canonical_checks(run)
    manual = [
        {"id": c["id"], "classification": c["classification"], "expected": c["expected"]}
        for c in policy["controls"] if c["readback"] == "manual-readback"
    ]
    try:
        live_findings, manual = run_live_policy_checks(client, policy)
        policy_findings.extend(live_findings)
        policy_findings.extend(run_live_label_checks(client))
        policy_findings.extend(run_live_label_automation_checks(client))
    except (ApiFailure, OSError, json.JSONDecodeError) as exc:
        infrastructure.append(finding("live-readback", str(exc)))
    return result(classify(policy_findings, infrastructure), policy_findings, infrastructure, manual)


def synthetic(mode):
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    manual = [{"id": c["id"], "classification": c["classification"], "expected": c["expected"]} for c in policy["controls"] if c["readback"] == "manual-readback"]
    if mode == "clean":
        return result("clean", [], [], manual)
    if mode == "policy-drift":
        return result("policy-drift", [finding("synthetic", "safe synthetic policy drift")], [], manual)
    if mode == "infrastructure-failure":
        return result("infrastructure-failure", [], [finding("synthetic", "safe synthetic readback failure")], manual)
    raise ValueError(mode)


def exit_code_for(classification):
    return {"clean": 0, "policy-drift": 1, "infrastructure-failure": 2}[classification]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--test-mode", choices=("live", "clean", "policy-drift", "infrastructure-failure"), default="live")
    parser.add_argument("--tool-install-status", help="Managed Go/zizmor/cargo-deny step outcomes; CI must supply this")
    args = parser.parse_args()
    try:
        if args.test_mode == "live":
            if args.tool_install_status is not None and args.tool_install_status != "success,success,success":
                raise ApiFailure("managed tool installation failed or was skipped; refusing preinstalled fallback")
            repository = os.environ.get("GITHUB_REPOSITORY")
            token = os.environ.get("GITHUB_TOKEN")
            if not repository or not token:
                raise ApiFailure("GITHUB_REPOSITORY and GITHUB_TOKEN are required for live audit")
            audit = run_audit(GitHubReadClient(repository, token))
        else:
            audit = synthetic(args.test_mode)
    except (ApiFailure, OSError, ValueError, json.JSONDecodeError) as exc:
        audit = result("infrastructure-failure", [], [finding("audit-runner", str(exc))], [])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(audit, indent=2, sort_keys=True))
    return exit_code_for(audit["classification"])


if __name__ == "__main__":
    raise SystemExit(main())
