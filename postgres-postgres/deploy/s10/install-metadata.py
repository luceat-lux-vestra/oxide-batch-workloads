#!/usr/bin/env python3
"""S10 deployment records and pointer publication. Not a build attestation."""

import filecmp
import hashlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path


def receipt(source: Path, revision: str, stage: Path, shell: str) -> None:
    workload = source.parent.parent
    repo = workload.parent
    validator = repo / ".github/scripts/validate-oxidebatch-provenance.py"
    actual = subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != revision:
        raise ValueError("declared revision does not match the checked-out source")
    changed = subprocess.check_output(
        ["git", "-C", repo, "status", "--porcelain", "--untracked-files=normal", "--",
         ".cargo", validator.relative_to(repo), workload.relative_to(repo)],
        text=True,
    )
    if changed:
        raise ValueError("workload source, deployment assets, and Cargo configuration must be clean")

    policy = runpy.run_path(str(validator))
    for directory in (repo, workload):
        policy["validate_cargo_source_config"](directory)
    version = policy["validate_campaign_graph"](workload)["oxide-batch"]
    lockfile = workload / "Cargo.lock"
    (dependency,) = (
        p for p in tomllib.loads(lockfile.read_text())["package"]
        if p["name"] == "oxide-batch"
    )
    manifest = tomllib.loads((workload / "Cargo.toml").read_text())
    features = manifest["dependencies"]["oxide-batch"]["features"]

    def digest(path):
        with path.open("rb") as input_file:
            return hashlib.file_digest(input_file, "sha256").hexdigest()

    workload_binary = "bin/postgres-postgres"
    controller_binary = "bin/postgres-postgres-endurancectl"
    data = {
        "schema": "oxide-batch-workloads.s10-deployment",
        "schema_version": 2,
        "repository_sha": actual,
        "oxide_batch_version": version,
        "oxide_batch_features": features,
        "oxide_batch_registry_source": dependency["source"],
        "cargo_lock_sha256": digest(lockfile),
        "binary_provenance": "operator-supplied; build not attested",
        "workload_binary": workload_binary,
        "workload_sha256": digest(stage / workload_binary),
        "controller_binary": controller_binary,
        "controller_sha256": digest(stage / controller_binary),
        "shell_binary": shell,
        "installed_at_unix_seconds_utc": int(time.time()),
    }
    (stage / "deployment.json").write_text(json.dumps(data, indent=2) + "\n")


def same_release(existing: Path, staged: Path) -> None:
    def read(path):
        if path.is_symlink() or not path.is_file():
            raise ValueError("deployment record is missing or is not a regular file")
        data = json.loads(path.read_text())
        if type(data.pop("installed_at_unix_seconds_utc", None)) is not int:
            raise ValueError("deployment record has no valid installation time")
        return data

    if existing.is_symlink() or read(existing / "deployment.json") != read(staged / "deployment.json"):
        raise ValueError("existing release has a different or legacy deployment record")
    for candidate in staged.rglob("*"):
        relative = candidate.relative_to(staged)
        installed = existing / relative
        if installed.is_symlink():
            raise ValueError(f"existing release contains a symlink at {relative}")
        if candidate.is_dir():
            if not installed.is_dir():
                raise ValueError(f"existing release directory missing: {relative}")
        elif relative != Path("deployment.json") and (
            not installed.is_file()
            or candidate.stat().st_mode != installed.stat().st_mode
            or not filecmp.cmp(candidate, installed, shallow=False)
        ):
            raise ValueError(f"existing release content differs: {relative}")


def publish_links(release: Path, current: Path, service: Path) -> None:
    with tempfile.TemporaryDirectory(dir=current.parent, prefix=".oxide-current.") as left, \
         tempfile.TemporaryDirectory(dir=service.parent, prefix=".oxide-service.") as right:
        pending_current = Path(left) / "current"
        pending_service = Path(right) / "service"
        previous_current = Path(left) / "previous"
        rollback_target = os.readlink(current) if current.is_symlink() else None
        pending_current.symlink_to(release)
        pending_service.symlink_to(release / "service")
        if rollback_target is not None:
            previous_current.symlink_to(rollback_target)
        os.replace(pending_current, current)
        try:
            os.replace(pending_service, service)
        except OSError:
            if rollback_target is None:
                current.unlink()
            else:
                os.replace(previous_current, current)
            raise


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    try:
        if command == "receipt":
            receipt(Path(args[0]), args[1], Path(args[2]), args[3])
        elif command == "same-release":
            same_release(*map(Path, args))
        elif command == "publish-links":
            publish_links(*map(Path, args))
        else:
            raise ValueError("unknown install metadata command")
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"S10 deployment refused: {error}")
