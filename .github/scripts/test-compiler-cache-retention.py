#!/usr/bin/env python3
"""Deterministic retention and failure/recovery controls; no live API writes."""

import unittest
from unittest.mock import Mock
from compiler_cache_retention import RetentionError, UnstableListing, plan, reconcile, scoped_entries

REF = "refs/heads/main"
PREFIX = "workloads-final-csv-postgres-sccache-v1-linux-arm64-"


def row(i, *, key=None, ref=REF, version="v1", stamp="2026-12-09T00:00:00Z"):
    return {"id": i, "key": key or PREFIX + "a" * 64 + "-" + "b" * 64 + "-" + f"{i:040x}",
            "ref": ref, "version": version, "created_at": stamp}


def page(rows, count=None):
    return {"total_count": len(rows) if count is None else count, "actions_caches": rows}


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.current = row(4)
        self.previous = row(3)
        self.old = row(2)
        self.delete = Mock()
        self.authority = Mock()

    def run_reconcile(self, snapshots):
        reconcile(Mock(side_effect=snapshots), self.delete, self.authority,
                  self.current["key"], pause=lambda _: None)

    def test_scope_and_pagination(self):
        other = row(7, ref="refs/pull/1/merge")
        foreign = row(8, key="unrelated")
        pages = [page([self.old, other], 4), page([foreign, self.current], 4)]
        self.assertEqual(scoped_entries(pages, REF, PREFIX), [self.old, self.current])

    def test_incomplete_or_duplicate_page(self):
        for pages in ([page([self.current], 2)], [page([self.current], 2)] * 2):
            with self.assertRaises(UnstableListing):
                scoped_entries(pages, REF, PREFIX)

    def test_invalid_metadata_fails_closed(self):
        for bad in ([], [page([{"id": "bad"}])], [page([row(6, key=PREFIX + "invalid")])]):
            with self.assertRaises(RetentionError):
                scoped_entries(bad, REF, PREFIX)

    def test_current_and_previous_tie_break(self):
        keep, delete = plan([self.previous, self.old, self.current], self.current["key"])
        self.assertEqual(keep, [self.current, self.previous])
        self.assertEqual(delete, [self.old])

    def test_exact_hit_noop(self):
        self.run_reconcile([[self.current, self.previous]])
        self.delete.assert_not_called()
        self.authority.assert_not_called()

    def test_delayed_visibility_and_deletion(self):
        full = [self.old, self.previous, self.current]
        self.run_reconcile([[self.previous, self.old], full, full, [self.current, self.previous]])
        self.delete.assert_called_once_with(2)
        self.authority.assert_called_once()

    def test_ambiguous_current_version_never_deletes(self):
        duplicate = row(5, key=self.current["key"], version="v2")
        with self.assertRaisesRegex(RetentionError, "ambiguous current"):
            self.run_reconcile([[self.current, duplicate, self.old]])
        self.delete.assert_not_called()

    def test_current_missing_exhaustion(self):
        with self.assertRaisesRegex(RetentionError, "did not converge"):
            self.run_reconcile([[self.previous, self.old]] * 5)
        self.delete.assert_not_called()

    def test_stale_authority_or_api_error(self):
        self.authority.side_effect = RetentionError("stale main")
        with self.assertRaisesRegex(RetentionError, "stale main"):
            self.run_reconcile([[self.current, self.previous, self.old]])
        self.delete.assert_not_called()
        with self.assertRaisesRegex(RetentionError, "API failure"):
            self.run_reconcile([RetentionError("API failure")])
        self.delete.assert_not_called()

    def test_delete_failure_and_nonconvergence(self):
        self.delete.side_effect = RetentionError("delete failed")
        full = [self.current, self.previous, self.old]
        with self.assertRaisesRegex(RetentionError, "delete failed"):
            self.run_reconcile([full])
        self.delete.reset_mock(side_effect=True)
        with self.assertRaisesRegex(RetentionError, "did not converge"):
            self.run_reconcile([full] * 5)
        self.delete.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
