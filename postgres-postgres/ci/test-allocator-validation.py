#!/usr/bin/env python3
"""Exercise allocator selection and failure propagation without compiling or a DB."""
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
STUBS = r'''
set -euo pipefail
source ci/allocator-validation.sh
rustc() { printf 'host: aarch64-unknown-linux-gnu\n'; }
cargo() {
  printf 'cargo %s\n' "$*"
  if [[ "$1" == check && "$*" == *,* ]]; then
    local features="${*: -1}"
    if [[ "${PAIR_MODE:-reject}" == unrelated ]]; then
      echo 'unrelated compiler error' >&2
    elif [[ "${PAIR_MODE:-reject}" == accept ]]; then
      return 0
    else
      echo "${features%,*} and ${features#*,} are mutually exclusive" >&2
    fi
    return 1
  fi
}
'''


class AllocatorScopeTests(unittest.TestCase):
    def invoke(self, command):
        return subprocess.run(
            ["bash", "-c", STUBS + "\n" + command],
            cwd=ROOT, text=True, capture_output=True, check=False,
        )

    def test_default_smoke_does_not_compile_optional_features(self):
        result = self.invoke("run_system_allocator_smoke")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("--features ", result.stdout)
        self.assertIn("run --import-name ci_allocator_system", result.stdout)
        self.assertIn("verify --import-name ci_allocator_system", result.stdout)
        self.assertEqual(result.stdout.count("cargo "), 5)

    def test_explicit_qualification_covers_registry_and_native_telemetry(self):
        result = self.invoke("run_allocator_variant_smoke")
        self.assertEqual(result.returncode, 0, result.stderr)
        for identity in ("system", "jemalloc", "mimalloc", "snmalloc", "tcmalloc"):
            self.assertIn("run --import-name ci_allocator_" + identity, result.stdout)
            self.assertIn("verify --import-name ci_allocator_" + identity, result.stdout)
        self.assertNotIn("ci_allocator_rpmalloc", result.stdout)
        self.assertEqual(result.stdout.count("selected_native_snapshot_is_structured"), 3)

    def test_msrv_qualification_checks_only_optional_and_telemetry_features(self):
        result = self.invoke("run_allocator_msrv_stage")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("cargo check "), 7)
        self.assertNotIn("cargo run ", result.stdout)
        self.assertNotIn("rpmalloc", result.stdout)

    def test_projection_failure_is_not_success(self):
        for function in ("run_allocator_variant_smoke", "run_allocator_msrv_stage"):
            with self.subTest(function=function):
                result = self.invoke("python3() { return 42; }; " + function)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("cargo ", result.stdout)

    def test_pair_must_fail_for_expected_reason(self):
        for mode in ("accept", "unrelated"):
            with self.subTest(mode=mode):
                result = self.invoke("PAIR_MODE=" + mode + "\nrun_allocator_variant_smoke")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("::error::", result.stderr)

    def test_routine_entrypoints_do_not_select_optional_qualification(self):
        source = (ROOT / "ci/validate").read_text()
        routine = source.split("run_ci_stage() {", 1)[1].split("run_msrv_stage() {", 1)[0]
        msrv = source.split("run_msrv_stage() {", 1)[1].split("run_allocator_stage() {", 1)[0]
        self.assertIn("run_system_allocator_smoke", routine)
        self.assertNotIn("run_allocator_variant_smoke", routine)
        self.assertNotIn("--features", msrv)
        self.assertNotIn("run_allocator_msrv_stage", msrv)
        self.assertIn("cargo build --locked --workspace --all-targets", msrv)


if __name__ == "__main__":
    unittest.main()
