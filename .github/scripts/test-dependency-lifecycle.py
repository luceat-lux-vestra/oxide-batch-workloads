#!/usr/bin/env python3
"""Positive and negative controls for the structural lifecycle authority."""
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

import dependency_lifecycle as lifecycle

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "security", pathlib.Path(__file__).with_name("validate-workflow-security.py")
)
security = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(security)


class LifecycleTests(unittest.TestCase):
    def test_java_lts_metadata_and_invalid_responses(self):
        import os
        helper = str(ROOT / ".github/scripts/java-lts.sh")
        for payload, expected in (
            ('{"most_recent_lts":25,"available_lts_releases":[21,25]}', "25"),
            ('{"most_recent_lts":29,"available_lts_releases":[21,25,29]}', "29"),
            ('{"most_recent_lts":25,"available_lts_releases":[25,29]}', None),
            ('{"most_recent_lts":"25","available_lts_releases":[25]}', None),
            ('{"most_recent_lts":25,"available_lts_releases":[]}', None),
        ):
            with self.subTest(payload=payload):
                env = dict(os.environ, LTS_FIXTURE=payload)
                result = subprocess.run(
                    ["bash", "-c", 'source "$1"; curl() { printf "%s" "$LTS_FIXTURE"; }; resolve_java_lts', "test", helper],
                    env=env, text=True, capture_output=True,
                )
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), expected)

    def test_live_tree(self):
        lifecycle.validate(ROOT, security.native_updaters(ROOT), security.load_structured_yaml, security.fail)

    def fixture(self, root):
        policy = root / ".github/dependency-update-policy.json"
        workflow = root / ".github/workflows/ci.yml"
        manifest = root / "work/Cargo.toml"
        for path in (policy, workflow, manifest):
            path.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text('[package]\nname="fixture"\nversion="0.0.1"\n', encoding="utf-8")
        label = "ubuntu-42.04-arm"  # synthetic future label, no provider availability claim
        workflow.write_text("jobs:\n  test:\n    runs-on: " + label + "\n    steps: []\n", encoding="utf-8")
        common = {"owner": "fixture", "authority": "fixture", "mechanism": "fixture", "validation": "fixture"}
        entries = [
            dict(common, id="work", kind="dependency_root", strategy="DEPENDABOT",
                 source_paths=["work/Cargo.toml"], provenance={"ecosystem": "cargo", "directory": "/work"}),
            dict(common, id="runner", kind="runner", strategy="REVIEWED_FREEZE",
                 source_paths=[".github/workflows/ci.yml"], provenance={"label": label},
                 revisit={"review_by": "2999-01-01", "rationale": "fixture", "trigger": "fixture", "evidence": "fixture"}),
        ]
        def write():
            policy.write_text(json.dumps({"entries": entries}), encoding="utf-8")
        write()
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        return entries, write, workflow

    def test_new_primary_and_companion_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            entries, write, workflow = self.fixture(root)
            owners = {("cargo", "/work"): {}}
            def validate():
                lifecycle.validate(root, owners, security.load_structured_yaml, security.fail)
            validate()
            (root / "work/Cargo.lock").write_text("version = 4\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "work/Cargo.lock"], check=True)
            validate()
            with self.assertRaisesRegex(security.WorkflowSecurityError, "native owner absent"):
                lifecycle.validate(root, {}, security.load_structured_yaml, security.fail)
            entries[1]["revisit"]["review_by"] = "2000-01-01"
            write()
            with self.assertRaisesRegex(security.WorkflowSecurityError, "expired reviewed constraint"):
                validate()
            entries[1]["revisit"]["review_by"] = "2999-01-01"
            write()
            workflow.write_text("jobs: {test: {runs-on: ubuntu-latest, steps: []}}\n", encoding="utf-8")
            with self.assertRaisesRegex(security.WorkflowSecurityError, "unowned or non-native runner"):
                validate()
            workflow.write_text("jobs: {test: {runs-on: ubuntu-42.04-arm, steps: []}}\n", encoding="utf-8")
            (root / "other").mkdir()
            (root / "other/Cargo.toml").write_text("[workspace]\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "other/Cargo.toml"], check=True)
            with self.assertRaisesRegex(security.WorkflowSecurityError, "missing/stale declaration owners"):
                validate()


    def test_actionlint_supplement_cannot_admit_other_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            path = root / ".github/actionlint.yaml"
            path.parent.mkdir()
            path.write_text("self-hosted-runner: {labels: [ubuntu-42.04-arm]}\n")
            owner = {"strategy": "UPDATE_PR", "source_paths": [".github/actionlint.yaml",
                     ".github/tools/actionlint/go.mod"], "provenance": {"label": "ubuntu-42.04-arm"}}
            args = (root, {".github/actionlint.yaml"}, [owner],
                    {"workflow": "ubuntu-42.04-arm"}, security.load_structured_yaml, security.fail)
            lifecycle.validate_actionlint(*args)
            path.write_text("self-hosted-runner: {labels: [ubuntu-42.04-arm, other]}\n")
            with self.assertRaisesRegex(security.WorkflowSecurityError, "registered GA runner only"):
                lifecycle.validate_actionlint(*args)

    def test_scale_overlay_cannot_hide_image_or_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            base = "work/docker-compose.yml"
            path = "work/benchmark/docker-compose.scale.yml"
            (root / path).parent.mkdir(parents=True)
            (root / base).write_text("services: {postgres: {image: postgres}}\n")
            (root / path).write_text("services: {postgres: {command: [postgres]}}\n")
            owner = {"strategy": "REVIEWED_FREEZE", "revisit": {"constraint": "EVIDENCE"},
                     "source_paths": [path]}
            args = (root, [owner], {base: ("docker-compose", "/work", "DEPENDABOT")},
                    security.load_structured_yaml, security.fail)
            lifecycle.validate_scale_overlay(*args)
            for field in ("image: postgres", "build: ."):
                (root / path).write_text("services: {postgres: {command: [postgres], " + field + "}}\n")
                with self.assertRaisesRegex(security.WorkflowSecurityError, "only commands"):
                    lifecycle.validate_scale_overlay(*args)

    def test_msrv_requires_exact_discovery_binding(self):
        with self.assertRaisesRegex(security.WorkflowSecurityError, "missing or ambiguous MSRV binding"):
            lifecycle.validate_msrv_binding(ROOT, set(), [], [("workflow", "job", {}, {})], security.fail)
        with self.assertRaisesRegex(security.WorkflowSecurityError, "invalid MSRV compatibility ownership"):
            lifecycle.validate_msrv_binding(ROOT, set(), [{"strategy": "UPDATE_PR"}],
                                            [("workflow", "job", {}, {})], security.fail)

    def test_msrv_discovery_rewire_and_primary_downgrade_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            manifest = "work/Cargo.toml"
            (root / manifest).parent.mkdir()
            (root / manifest).write_text('[package]\nname="work"\nversion="0.0.1"\nrust-version="1.85"\n')
            (root / "workloads.json").write_text(json.dumps({"workloads": [
                {"path": "work", "msrv": {"declared": True}}], "fixtures": []}))
            path = ".github/workflows/ci.yml"
            discover_path = ".github/scripts/discover-msrv-workloads.py"
            validator_path = ".github/scripts/validate-workload-registry.py"
            tracked = {manifest, path, "workloads.json", discover_path, validator_path}
            owner = {"strategy": "REVIEWED_FREEZE", "revisit": {"constraint": "COMPATIBILITY"},
                     "source_paths": sorted(tracked),
                     "provenance": {"selector": "${{ matrix.msrv.version }}", "job": "msrv-shard"}}
            job = {"needs": "discover", "strategy": {
                "matrix": "${{ fromJson(needs.discover.outputs.msrv-workloads) }}"}}
            primary = {"uses": "dtolnay/rust-toolchain@fixture", "with": {"toolchain": "stable"}}
            jobs = {"ci-shard": {"steps": [primary]}, "discover": {
                "outputs": {"msrv-workloads": "${{ steps.discover-msrv.outputs.workloads }}"},
                "steps": [{"id": "discover-msrv", "run":
                           "matrix=$(python3 " + discover_path + ")\n"
                           'echo "workloads=$matrix" >> "$GITHUB_OUTPUT"'}]},
                "workloads-msrv": {"needs": ["discover", "msrv-shard"]}}
            args = (root, tracked, [owner], [(path, "msrv-shard", job, jobs)], security.fail)
            lifecycle.validate_msrv_binding(*args)
            job["strategy"]["matrix"] = "${{ fromJson(needs.discover.outputs.workloads) }}"
            with self.assertRaisesRegex(security.WorkflowSecurityError, "not bound"):
                lifecycle.validate_msrv_binding(*args)
            job["strategy"]["matrix"] = "${{ fromJson(needs.discover.outputs.msrv-workloads) }}"
            primary["with"]["toolchain"] = "1.85"
            with self.assertRaisesRegex(security.WorkflowSecurityError, "must follow stable"):
                lifecycle.validate_msrv_binding(*args)
            with self.assertRaisesRegex(security.WorkflowSecurityError, "missing or ambiguous MSRV"):
                lifecycle.validate_msrv_binding(root, tracked, [], [], security.fail)

    def test_oci_digest_consumer_exact_service_binding(self):
        import copy
        manifest = ROOT / "payment-reference/deploy/longrun/image-manifest.py"
        spec = importlib.util.spec_from_file_location("manifest_fixture", manifest)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        live = security.load_structured_yaml(ROOT / "payment-reference/deploy/longrun/compose.oci.yaml")
        def validate(model):
            lifecycle.validate_oci_consumer(model, module.EXPECTED, security.fail)
        validate(live)
        for mutation in (
            lambda m: m["services"]["gateway"].update(image="gateway:latest"),
            lambda m: m["services"]["gateway"].update(image=m["services"]["merchant"]["image"]),
            lambda m: m["services"]["gateway"].update(build="."),
            lambda m: m["services"]["gateway"].update(extends="other"),
            lambda m: m.update(include=["other.yml"]),
            lambda m: m["services"].pop("merchant-db"),
            lambda m: m["services"].update(unowned={"image": "postgres"}),
        ):
            model = copy.deepcopy(live)
            mutation(model)
            with self.assertRaisesRegex(security.WorkflowSecurityError, "OCI"):
                validate(model)

    def test_sandbox_release_inputs_fail_closed(self):
        import copy
        deploy = ROOT / "payment-reference/deploy"
        lock = json.loads((deploy / "third-party.lock.json").read_text())["components"]["payment_sandbox"]
        docker = (deploy / "payment-sandbox/Dockerfile").read_text()
        compose = security.load_structured_yaml(deploy / "compose.yaml")
        publish = (deploy / "longrun/publish-image.sh").read_text()
        def validate(component=lock, build=docker, model=compose, script=publish):
            lifecycle.validate_sandbox_inputs(component, build, model, script,
                                              "proxynth/payment-sandbox", security.fail)
        validate()
        for field, value in (("release", "v9.9.9"), ("source_commit", "b" * 40)):
            with self.assertRaisesRegex(security.WorkflowSecurityError, "sandbox"):
                validate(component=dict(lock, **{field: value}))
        for arch in ("amd64", "arm64"):
            changed = copy.deepcopy(lock)
            changed["linux_" + arch + "_asset"]["sha256"] = "b" * 64
            with self.assertRaisesRegex(security.WorkflowSecurityError, "architecture hashes"):
                validate(component=changed)
        # Regression: actual Docker RUN case rows end in a literal backslash.
        # Missing, duplicate and malformed rows remain fail-closed.
        for arch in ("amd64", "arm64"):
            row = next(line for line in docker.splitlines()
                       if line.strip().startswith(arch + ") expected="))
            self.assertTrue(row.endswith(chr(92)))
            for mutated in (
                docker.replace(row, "", 1),
                docker.replace(row, row + "\n" + row, 1),
                docker.replace(row, row.removesuffix(chr(92)), 1),
            ):
                with self.assertRaisesRegex(security.WorkflowSecurityError, "architecture hashes"):
                    validate(build=mutated)
        for build in (
            docker.replace("sha256sum --check -", "true"),
            docker.replace('git fetch --depth=1', 'git fetch'),
            docker + "\nARG PAYMENT_SANDBOX_VERSION=9.9.9\n",
        ):
            with self.assertRaisesRegex(security.WorkflowSecurityError, "sandbox"):
                validate(build=build)
        changed = copy.deepcopy(compose)
        changed["services"]["payment-sandbox"]["build"]["args"] = {"PAYMENT_SANDBOX_VERSION": "9.9.9"}
        with self.assertRaisesRegex(security.WorkflowSecurityError, "without release overrides"):
            validate(model=changed)
        with self.assertRaisesRegex(security.WorkflowSecurityError, "publication"):
            validate(script=publish.replace('context="payment-reference/deploy/payment-sandbox"', 'context="."'))
        with self.assertRaisesRegex(security.WorkflowSecurityError, "publication"):
            validate(script=publish + "\ndocker build --build-arg PAYMENT_SANDBOX_VERSION=9.9.9 .\n")
        with self.assertRaisesRegex(security.WorkflowSecurityError, "publication"):
            validate(script=publish.replace('if [ "$service" = "killbill" ]; then',
                                            'if [ "$service" = "payment-sandbox" ]; then'))

    def test_postgres_reference_inputs_follow_native_versions_and_reject_drift(self):
        import copy
        deploy = ROOT / "payment-reference/deploy"
        component = json.loads((deploy / "third-party.lock.json").read_text())["components"]["postgres"]
        db = (deploy / "killbill-db/Dockerfile").read_text()
        compose = security.load_structured_yaml(deploy / "compose.yaml")
        publish = (deploy / "longrun/publish-image.sh").read_text()
        def validate(c=component, d=db, m=compose, p=publish):
            lifecycle.validate_postgres_inputs(c, d, m, p, security.fail)
        validate()
        source = component["image"]
        changed = copy.deepcopy(compose)
        for name in ("gateway-db", "merchant-db"):
            changed["services"][name]["image"] = "postgres:99.1-bookworm"
        validate(dict(component, image="postgres:99.1-bookworm"), db.replace(source, "postgres:99.1-bookworm"), changed)
        for c, d, m, p in (
            (dict(component, image="postgres:latest"), db, compose, publish),
            (component, db.replace(source, "postgres:99.1-bookworm"), compose, publish),
            (component, db, changed, publish),
            (component, db, compose, publish.replace('source_image="$(python3 payment-reference/deploy/longrun/image-manifest.py postgres-source)"', 'source_image="postgres:latest"')),
        ):
            with self.assertRaisesRegex(security.WorkflowSecurityError, "PostgreSQL"):
                validate(c, d, m, p)
        overridden = copy.deepcopy(compose)
        overridden["services"]["killbill-db"]["build"]["args"] = {"POSTGRES_IMAGE": "postgres:latest"}
        with self.assertRaisesRegex(security.WorkflowSecurityError, "PostgreSQL"):
            validate(m=overridden)

    def test_killbill_gc_option_migration(self):
        import os
        hook = ROOT / "payment-reference/deploy/killbill/prepare-jvm.sh"
        flag = "-XX:+ScavengeBeforeFullGC"
        for status, message, config, expected in (
            (0, "accepted", "  " + flag + "\n-XX:+UseG1GC\n", "  " + flag + "\n-XX:+UseG1GC\n"),
            (1, "Unrecognized VM option 'ScavengeBeforeFullGC'", "  " + flag + "\n-XX:+UseG1GC\n", "-XX:+UseG1GC\n"),
            (1, "Unrecognized VM option 'ScavengeBeforeFullGC'", "-XX:+UseG1GC\n", "-XX:+UseG1GC\n"),
            (1, "Unrecognized VM option 'ScavengeBeforeFullGC'", flag + " " + flag + "\n", None),
            (1, "Unrecognized VM option 'ScavengeBeforeFullGC'", flag + "\n" + flag + "\n", None),
            (1, "different fatal error", "  " + flag + "\n", None),
        ):
            with self.subTest(status=status, message=message, config=config):
                with tempfile.TemporaryDirectory() as tmp:
                    root = pathlib.Path(tmp)
                    (root / "bin").mkdir()
                    java = root / "bin/java"
                    java.write_text('#!/bin/sh\nprintf "%s\\n" "$JAVA_FIXTURE" >&2\nexit "$JAVA_STATUS"\n')
                    java.chmod(0o755)
                    setenv = root / "bin/setenv.sh"
                    setenv.write_text(config)
                    env = dict(os.environ, JAVA_HOME=tmp, CATALINA_BASE=tmp,
                               JAVA_FIXTURE=message, JAVA_STATUS=str(status))
                    result = subprocess.run(["sh", str(hook)], env=env, text=True, capture_output=True)
                    if expected is None:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(setenv.read_text(), config)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(setenv.read_text(), expected)

    def test_killbill_native_discovery_and_coupled_release(self):
        import copy
        import xml.etree.ElementTree as ET
        deploy = ROOT / "payment-reference/deploy"
        components = json.loads((deploy / "third-party.lock.json").read_text())["components"]
        docker = (deploy / "killbill/Dockerfile").read_text()
        db = (deploy / "killbill-db/Dockerfile").read_text()
        ddl = (deploy / "killbill-db/killbill-ddl.lock").read_text()
        pom = ET.parse(ROOT / "payment-reference/adapters/killbill-payment-sandbox/pom.xml").getroot()
        def validate(c=components, d=docker, b=db, l=ddl, p=pom):
            lifecycle.validate_killbill_inputs(c, d, b, l, p, security.fail)
        validate()
        lifecycle.validate_killbill_updater({"schedule": {"interval": "weekly"}}, security.fail)
        for key in ("ignore", "allow", "exclude-paths"):
            with self.assertRaisesRegex(security.WorkflowSecurityError, "must not restrict"):
                lifecycle.validate_killbill_updater({key: ["fixture"]}, security.fail)
        image = components["killbill"]["image"]
        for changed in (docker.replace(image, "killbill/killbill:99.0.0"),
                        docker.replace(image, image + "@" + components["killbill"]["image_index_digest"])):
            with self.assertRaisesRegex(security.WorkflowSecurityError, "without a digest pin"):
                validate(d=changed)
        for changed in (
            docker.replace("COPY --from=plugin-build /opt/java/openjdk /opt/workloads-java", ""),
            docker.replace("ENV JAVA_HOME=/opt/workloads-java", "ENV JAVA_HOME=/old-java"),
            docker.replace('test "$(command -v java)" = "$JAVA_HOME/bin/java"', "true"),
        ):
            with self.assertRaisesRegex(security.WorkflowSecurityError, "selected latest-LTS"):
                validate(d=changed)
        for changed in (
            docker.replace("RUN sh /tmp/prepare-killbill-jvm.sh", ""),
            docker.replace("RUN sh /tmp/prepare-killbill-jvm.sh",
                           "RUN sh /tmp/prepare-killbill-jvm.sh && rm /tmp/prepare-killbill-jvm.sh"),
            docker + "\nUSER root\n",
        ):
            with self.assertRaisesRegex(security.WorkflowSecurityError, "non-root provider"):
                validate(d=changed)
        for tag in ("maven.compiler.release", "maven.compiler.testRelease"):
            altered = copy.deepcopy(pom)
            altered.find("./{*}properties/{*}" + tag).text = "11"
            with self.assertRaisesRegex(security.WorkflowSecurityError, "release must follow"):
                validate(p=altered)
        revision = components["killbill"]["source_commit"]
        with self.assertRaisesRegex(security.WorkflowSecurityError, "DDL source revision"):
            validate(b=db.replace(revision, "a" * 40))
        with self.assertRaisesRegex(security.WorkflowSecurityError, "manifest header"):
            validate(l=ddl.replace(revision, "b" * 40))
        row = next(line for line in ddl.splitlines() if not line.startswith("#"))
        with self.assertRaisesRegex(security.WorkflowSecurityError, "duplicate"):
            validate(l=ddl + "\n" + row + "\n")
        with self.assertRaisesRegex(security.WorkflowSecurityError, "blob verification"):
            validate(b=db.replace('test "$actual" = "$expected"', "true"))
        altered = copy.deepcopy(pom)
        altered.find("./{*}parent/{*}version").text = "99.0.0"
        with self.assertRaisesRegex(security.WorkflowSecurityError, "Maven parent"):
            validate(p=altered)
        altered = copy.deepcopy(pom)
        dependency = next(node for node in altered.findall("./{*}dependencies/{*}dependency")
                          if node.findtext("{*}artifactId") == "killbill-api")
        ET.SubElement(dependency, "version").text = "99.0.0"
        with self.assertRaisesRegex(security.WorkflowSecurityError, "inherit"):
            validate(p=altered)

    def test_managed_installation_failure_cannot_report_clean(self):
        for script, outcomes in (
            ("run-hardening-drift-audit.py", "success,failure,success"),
            ("run-scheduled-supply-chain-audit.py", "failure"),
        ):
            with self.subTest(script=script), tempfile.TemporaryDirectory() as tmp:
                path = pathlib.Path(tmp) / "audit.json"
                run = subprocess.run(
                    [sys.executable, str(ROOT / ".github/scripts" / script),
                     "--output", str(path), "--tool-install-status", outcomes],
                    text=True, capture_output=True,
                )
                self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                self.assertEqual(json.loads(path.read_text())["classification"], "infrastructure-failure")


if __name__ == "__main__":
    unittest.main()
