#!/usr/bin/env python3
"""Classify the existing trusted-main CSV compiler seed's input surface."""

import argparse
import os
from pathlib import Path
import re
import subprocess

SHA = re.compile(r"[0-9a-f]{40}")
SEED_FILES = {
    b"csv-postgres/Cargo.toml",
    b"csv-postgres/Cargo.lock",
    b"csv-postgres/rust-toolchain",
    b"csv-postgres/rust-toolchain.toml",
    b"csv-postgres/ci/validate",
    b"csv-postgres/ci/prepare",
    b"csv-postgres/ci/cache-inputs",
    b"rust-toolchain",
    b"rust-toolchain.toml",
    b".github/workflows/ci.yml",
    b".github/workflows/main-ci.yml",
    b".github/workflows/sccache-final-main-producer.yml",
    b".github/scripts/final_cache_scope.py",
    b".github/scripts/final_cache_receipt.py",
    b".github/scripts/compiler_cache_retention.py",
}
SEED_PREFIXES = (b"csv-postgres/.cargo/", b".cargo/")


def selects(changed: bytes) -> bool:
    """Git -z output: never infer a filename from a newline or rename."""
    if changed and not changed.endswith(b"\0"):
        raise ValueError("incomplete Git change stream")
    return any(
        path in SEED_FILES or path.startswith(SEED_PREFIXES)
        for path in changed.split(b"\0")
    )


def git(*args: str) -> bytes:
    return subprocess.run(
        ["git", *args], check=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=30,
    ).stdout


def classify(before: str, head: str) -> bool:
    """An uncertain diff alone never skips a seed on exact reviewed main."""
    if (
        os.environ.get("GITHUB_EVENT_NAME") != "push"
        or os.environ.get("GITHUB_REF") != "refs/heads/main"
        or not SHA.fullmatch(head)
        or git("rev-parse", "HEAD").strip() != head.encode("ascii")
        or os.environ.get("GITHUB_SHA") != head
    ):
        raise ValueError("seed classification requires the exact main push")
    if not SHA.fullmatch(before) or before == "0" * 40:
        return True
    try:
        # Removed/renamed cache inputs count as changes too.
        git("merge-base", "--is-ancestor", before, head)
        return selects(git("diff", "--no-renames", "--name-only", "-z", before, head))
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
        return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--github-output", required=True, type=Path)
    args = parser.parse_args()
    with args.github_output.open("a", encoding="utf-8") as output:
        output.write(f"required={str(classify(args.before, args.head)).lower()}\n")


if __name__ == "__main__":
    main()
