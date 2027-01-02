#!/usr/bin/env python3
"""Inert exact-byte key for protected-main Final cache retention."""

import argparse
from pathlib import Path
import re

PREFIX = "workloads-final-csv-postgres-sccache-v1-linux-arm64-"
SHA = re.compile(r"[0-9a-f]{40}")
POSITIVE = re.compile(r"[1-9][0-9]{0,19}")


def header(sha: str, run_id: str, attempt: str) -> bytes:
    if not SHA.fullmatch(sha) or not POSITIVE.fullmatch(run_id) or not POSITIVE.fullmatch(attempt):
        raise ValueError("invalid cache decision source/run/attempt")
    return f"v1:{sha}:{run_id}:{attempt}:".encode("ascii")


def key_valid(key: str, sha: str) -> bool:
    return bool(re.fullmatch(re.escape(PREFIX) + r"[0-9a-f]{64}-[0-9a-f]{64}-" + sha, key))


def record(sha, run_id, attempt, key) -> bytes:
    identity = header(sha, run_id, attempt)
    if not key_valid(key, sha):
        raise ValueError("unqualified cache seed key")
    return identity + key.encode("ascii") + b"\n"


def verify(data: bytes, sha, run_id, attempt) -> str:
    identity = header(sha, run_id, attempt)
    # Exact binary match: do not normalize whitespace, NUL, or multiple lines.
    pattern = re.escape(identity) + re.escape(PREFIX.encode("ascii")) + rb"[0-9a-f]{64}-[0-9a-f]{64}-" + sha.encode("ascii") + rb"\n"
    if not re.fullmatch(pattern, data):
        raise ValueError("malformed or mismatched cache key")
    return data[len(identity):-1].decode("ascii")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("record", "verify"):
        command = subcommands.add_parser(mode)
        command.add_argument("--sha", required=True)
        command.add_argument("--run-id", required=True)
        command.add_argument("--attempt", required=True)
        command.add_argument("--file", required=True, type=Path)
        if mode == "record":
            command.add_argument("--key", required=True)
        else:
            command.add_argument("--github-output", required=True, type=Path)
    args = parser.parse_args()
    if args.mode == "record":
        args.file.write_bytes(record(args.sha, args.run_id, args.attempt, args.key))
    else:
        if args.file.is_symlink() or not args.file.is_file():
            raise ValueError("cache decision is not a regular receipt")
        with args.file.open("rb") as receipt:
            data = receipt.read(512)
        key = verify(data, args.sha, args.run_id, args.attempt)
        with args.github_output.open("a", encoding="utf-8") as output:
            output.write(f"key={key}\n")


if __name__ == "__main__":
    main()
