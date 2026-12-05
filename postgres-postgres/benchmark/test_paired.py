#!/usr/bin/env python3
import importlib.util
import json
import math
import pathlib
import tempfile
import textwrap
import unittest

MODULE_PATH = pathlib.Path(__file__).with_name("paired.py")
SPEC = importlib.util.spec_from_file_location("paired", MODULE_PATH)
assert SPEC and SPEC.loader
paired = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(paired)


class PairedHarnessTests(unittest.TestCase):
    def test_candidate_order_alternates(self):
        self.assertEqual(paired.candidate_order(0), ("oxide", "raw"))
        self.assertEqual(paired.candidate_order(1), ("raw", "oxide"))
        self.assertEqual(paired.candidate_order(2), ("oxide", "raw"))

    def test_recovery_kill_chunk_targets_durable_prefix_near_half(self):
        self.assertEqual(paired.recovery_kill_chunk(1_000_000, 1_000), 501)
        durable = (501 - 1) * 1_000
        self.assertEqual(durable, 500_000)
        with self.assertRaises(ValueError):
            paired.recovery_kill_chunk(300, 100)

    def test_writer_metrics_preserve_pinned_writer_bounds(self):
        metrics = paired.writer_metrics(1_000, 1_000)
        self.assertEqual(metrics["committed_chunks"], 1)
        self.assertEqual(metrics["writer_statements"], 4)
        self.assertEqual(metrics["bound_parameters_total"], 7_000)
        self.assertEqual(metrics["max_parameters_per_statement"], 2_000)
        self.assertEqual(metrics["rows_per_full_statement"], 285)
        self.assertEqual(metrics["max_bound_parameters_per_full_statement"], 1_995)

    def test_distribution_includes_p95(self):
        summary = paired.distribution([1.0, 2.0, 3.0, 4.0, 5.0])
        self.assertTrue(math.isclose(summary["p95"], 4.8))
        self.assertEqual(summary["median"], 3.0)

    def test_summary_uses_measured_pairs_and_paired_ratios(self):
        pairs = []
        for index, oxide_elapsed in enumerate((2.0, 4.0), 1):
            oxide = {
                "elapsed_seconds": oxide_elapsed,
                "rows_per_second": 100.0 / oxide_elapsed,
                "max_rss_kib": 100 + index,
                "user_cpu_seconds": 1.0,
                "system_cpu_seconds": 0.5,
            }
            raw = {
                "elapsed_seconds": oxide_elapsed / 2.0,
                "rows_per_second": 100.0 / (oxide_elapsed / 2.0),
                "max_rss_kib": 50 + index,
                "user_cpu_seconds": 0.5,
                "system_cpu_seconds": 0.25,
            }
            pairs.append(
                {
                    "candidates": {"oxide": oxide, "raw": raw},
                    "ratios": paired.paired_ratios(oxide, raw),
                }
            )
        summary = paired.summarize_pairs(pairs)
        self.assertEqual(summary["measured_pairs"], 2)
        self.assertEqual(summary["paired_ratios"]["elapsed_raw_to_oxide"]["median"], 0.5)
        self.assertEqual(summary["paired_ratios"]["throughput_raw_to_oxide"]["median"], 2.0)

    def test_parse_verify_report_rejects_mismatch(self):
        report = {
            "import_name": "x",
            "source_digest": "a" * 64,
            "source_rows": 10,
            "destination_rows": 9,
            "row_counts_match": False,
            "expected_digest_sha256": "b" * 64,
            "actual_digest_sha256": "c" * 64,
            "digests_match": False,
            "total_mismatches": 1,
            "mismatches": [],
            "mismatches_truncated": False,
        }
        with self.assertRaises(RuntimeError):
            paired.parse_verify_report(json.dumps(report), 10)

    def test_recovery_accounting_separates_observations_and_estimates(self):
        verification = {
            "source_digest": "a" * 64, "source_rows": 250,
            "destination_rows": 250, "row_counts_match": True,
            "expected_digest_sha256": "b" * 64,
            "actual_digest_sha256": "b" * 64, "digests_match": True,
            "total_mismatches": 0,
        }
        durable = {"committed_rows": 200, "last_customer_id": 200}
        report = paired.recovery_accounting(
            rows=250, chunk_size=100, kill_chunk=3,
            durable_business=durable, verification=verification,
        )
        self.assertEqual(report["observed"], {
            "durable_business_rows": 200, "durable_business_last_customer_id": 200,
            "final_source_rows": 250, "final_destination_rows": 250,
            "final_verifier_mismatches": 0,
        })
        self.assertEqual(report["scenario_expected"], {
            "durable_business_rows": 200, "reprocessed_rows": 50,
        })
        self.assertEqual(report["not_observed"], {
            "actual_resume_checkpoint_position": None, "actual_reprocessed_rows": None,
            "duplicate_processing_attempts": None, "skipped_processing_attempts": None,
        })
        for bad in (
            {"committed_rows": 199, "last_customer_id": 200},
            {"committed_rows": 200, "last_customer_id": 201},
        ):
            with self.assertRaises(RuntimeError):
                paired.recovery_accounting(
                    rows=250, chunk_size=100, kill_chunk=3,
                    durable_business=bad, verification=verification,
                )
        for bad in (
            dict(verification, destination_rows=249),
            dict(verification, total_mismatches=1),
            dict(verification, actual_digest_sha256="c" * 64),
        ):
            with self.assertRaises(RuntimeError):
                paired.recovery_accounting(
                    rows=250, chunk_size=100, kill_chunk=3,
                    durable_business=durable, verification=bad,
                )
        with self.assertRaises(ValueError):
            paired.recovery_accounting(
                rows=250, chunk_size=100, kill_chunk=4,
                durable_business=durable, verification=verification,
            )

    def test_paired_recovery_uses_versioned_shared_accounting(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        self.assertIn('"schema_version": 2', source)
        self.assertIn('"resume_accounting": recovery_accounting(', source)
        self.assertIn('"status": "scenario-derived-not-measured"', source)
        for key in ("duplicate_rows", "skipped_rows", "lost_rows"):
            self.assertNotIn(f'"{key}": 0', source)

    def test_database_url_replaces_only_database_path_and_rejects_unsafe_name(self):
        url = paired.database_url(
            "postgresql://user:pass@localhost:5434/postgres_postgres_workload",
            "bench_c_m_01_o",
        )
        self.assertEqual(url, "postgresql://user:pass@localhost:5434/bench_c_m_01_o")
        with self.assertRaises(ValueError):
            paired.database_url(url, "bad-name;drop")

    def test_lock_package_records_source_and_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "Cargo.lock"
            path.write_text(
                textwrap.dedent(
                    """
                    version = 4

                    [[package]]
                    name = "oxide-batch"
                    version = "0.7.0"
                    source = "registry+https://github.com/rust-lang/crates.io-index"
                    checksum = "deadbeef"
                    """
                ).strip()
                + "\n",
                encoding="utf-8",
            )
            package = paired.lock_package(path, "oxide-batch", "0.7.0")
            self.assertEqual(package["source"], "registry+https://github.com/rust-lang/crates.io-index")
            self.assertEqual(package["checksum"], "deadbeef")

    def test_lock_direct_dependency_resolves_actual_version_and_rejects_ambiguity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "Cargo.lock"
            owner = (
                'version = 4\n\n[[package]]\nname = "raw-sqlx"\n'
                'version = "0.1.0"\ndependencies = ["sqlx"]\n'
            )
            registry = 'source = "registry+https://github.com/rust-lang/crates.io-index"\n'
            first = '\n[[package]]\nname = "sqlx"\nversion = "0.9.1"\n' + registry + 'checksum = "one"\n'
            second = '\n[[package]]\nname = "sqlx"\nversion = "0.9.2"\n' + registry + 'checksum = "two"\n'
            path.write_text(owner + second, encoding="utf-8")
            self.assertEqual(paired.lock_direct_dependency(path, "raw-sqlx", "sqlx")["version"], "0.9.2")
            path.write_text(owner + first + second, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "expected exactly one Cargo.lock package"):
                paired.lock_direct_dependency(path, "raw-sqlx", "sqlx")
            path.write_text(owner.replace('"sqlx"', '"sqlx 0.9.2"') + first + second, encoding="utf-8")
            self.assertEqual(paired.lock_direct_dependency(path, "raw-sqlx", "sqlx")["checksum"], "two")
            path.write_text(owner.replace('"sqlx"', '"other"') + second, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "expected exactly one direct"):
                paired.lock_direct_dependency(path, "raw-sqlx", "sqlx")

    def test_sample_database_names_are_safe_and_distinct(self):
        names = {
            paired.sample_database_name(mode, kind, ordinal, candidate)
            for mode in paired.READER_MODES
            for kind in ("warmup", "measured", "recovery")
            for ordinal in (1, 2)
            for candidate in paired.CANDIDATES
        }
        self.assertEqual(len(names), 24)
        self.assertTrue(all(paired.DATABASE_NAME.fullmatch(name) for name in names))

    def test_workflow_canonical_defaults_and_security_shape(self):
        path = MODULE_PATH.parents[2] / ".github" / "workflows" / "benchmark-postgres-postgres-paired.yml"
        text = path.read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", text)
        self.assertNotIn("pull_request:", text)
        self.assertNotIn("push:", text)
        for value in ('default: "1000000"', 'default: "20260904"', 'default: "1000"', 'default: "500"', 'default: "750"', 'default: "2"', 'default: "7"'):
            self.assertIn(value, text)
        self.assertRegex(text, r"(?m)^    runs-on: ubuntu-\d{2}\.(?:0[1-9]|1[0-2])-arm$")
        self.assertIn("permissions:\n  contents: read", text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("continue-on-error: true", text)
        self.assertIn("if: always()", text)
        self.assertIn("retention-days: 30", text)


if __name__ == "__main__":
    unittest.main()
