#!/usr/bin/env python3
"""Reconcile one protected-main compiler cache family, never other caches."""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime


class RetentionError(RuntimeError):
    pass


class UnstableListing(RetentionError):
    pass


def gh_api(*args):
    result = subprocess.run(
        ["gh", "api", "-H", "Accept: application/vnd.github+json", *args],
        capture_output=True, text=True, check=False, timeout=60,
    )
    if result.returncode:
        raise RetentionError(f"gh api {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def scoped_entries(pages, ref, prefix):
    if not isinstance(pages, list) or not pages:
        raise RetentionError("cache API returned no pagination envelope")
    counts = set()
    rows = {}
    for page in pages:
        if not isinstance(page, dict) or type(page.get("total_count")) is not int:
            raise RetentionError("invalid cache API page count")
        counts.add(page["total_count"])
        entries = page.get("actions_caches")
        if not isinstance(entries, list):
            raise RetentionError("invalid cache API page entries")
        for entry in entries:
            if not isinstance(entry, dict) or type(entry.get("id")) is not int or entry["id"] <= 0:
                raise RetentionError("invalid cache ID")
            if entry["id"] in rows:
                raise UnstableListing("duplicate cache ID in paginated listing")
            if not all(isinstance(entry.get(k), str) for k in ("ref", "key", "version", "created_at")):
                raise RetentionError("invalid cache metadata")
            rows[entry["id"]] = entry
    if counts != {len(rows)}:
        raise UnstableListing(f"incomplete or changing cache listing: counts={sorted(counts)}, unique={len(rows)}")
    scoped = [e for e in rows.values() if e["ref"] == ref and e["key"].startswith(prefix)]
    for entry in scoped:
        if not re.fullmatch(re.escape(prefix) + r"[0-9a-f]{64}-[0-9a-f]{64}-[0-9a-f]{40}", entry["key"]):
            raise RetentionError(f"unrecognized cache key in owned family: id={entry['id']}")
        if not entry["version"]:
            raise RetentionError(f"missing archive version: id={entry['id']}")
    return scoped


def plan(entries, current):
    exact = [e for e in entries if e["key"] == current]
    if not exact:
        raise UnstableListing("current cache not visible; refusing to prune")
    if len(exact) != 1:
        raise RetentionError(f"ambiguous current cache versions: ids={[e['id'] for e in exact]}; refusing to prune")
    previous = [e for e in entries if e["key"] != current]
    # The API timestamp and ID form a deterministic ordering even on ties.
    previous.sort(key=lambda e: (datetime.fromisoformat(e["created_at"]), e["id"]), reverse=True)
    return exact + previous[:1], previous[1:]


def reconcile(list_entries, delete, assert_current, current, *, pause=time.sleep):
    deleted = set()
    for attempt in range(1, 6):
        try:
            entries = list_entries()
            keep, remove = plan(entries, current)
        except UnstableListing as exc:
            print(f"retention attempt {attempt}/5: {exc}", flush=True)
        else:
            print(f"retention attempt {attempt}/5: count={len(entries)}, keep={[e['id'] for e in keep]}, remove={[e['id'] for e in remove]}", flush=True)
            if not remove:
                print(f"retained {len(keep)} protected-main compiler cache entries", flush=True)
                return
            for entry in remove:
                cache_id = entry["id"]
                if cache_id not in deleted:
                    assert_current()
                    delete(cache_id)
                    deleted.add(cache_id)
        if attempt < 5:
            pause(2)
    raise RetentionError("cache retention did not converge after 5 observations")


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    branch = os.environ["DEFAULT_BRANCH"]
    sha = os.environ["GITHUB_SHA"]
    ref = "refs/heads/" + branch
    prefix = os.environ["ROOT_PREFIX"]
    current = os.environ["CURRENT_KEY"]
    if os.environ["GITHUB_REF"] != ref or branch != "main":
        raise RetentionError("retention requires protected main")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RetentionError("invalid repository or source identity")
    if not re.fullmatch(r"workloads-(fast|final-csv-postgres)-sccache-v1-linux-arm64-", prefix):
        raise RetentionError("unrecognized compiler cache family")
    if not re.fullmatch(re.escape(prefix) + r"[0-9a-f]{64}-[0-9a-f]{64}-" + sha, current):
        raise RetentionError("current cache key does not match protected source")
    endpoint = f"repos/{repo}/actions/caches"

    def list_entries():
        raw = gh_api("--method", "GET", "--paginate", "--slurp", endpoint,
                     "-f", "ref=" + ref, "-f", "key=" + prefix, "-f", "per_page=100",
                     "-f", "sort=created_at", "-f", "direction=desc")
        return scoped_entries(json.loads(raw), ref, prefix)

    def assert_current():
        remote = json.loads(gh_api(f"repos/{repo}/git/ref/heads/{branch}"))["object"]["sha"]
        if remote != sha:
            raise RetentionError(f"main advanced to {remote}; refusing stale cache deletion")

    def delete(cache_id):
        print(f"deleting owned cache id={cache_id}", flush=True)
        gh_api("--method", "DELETE", f"{endpoint}/{cache_id}")

    reconcile(list_entries, delete, assert_current, current)


if __name__ == "__main__":
    try:
        main()
    except (RetentionError, ValueError, KeyError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"cache retention failed: {exc}", file=sys.stderr)
        sys.exit(1)
