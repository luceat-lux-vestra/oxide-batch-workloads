#!/usr/bin/env python3
"""Validate or refresh Cargo.lock files for canonical workload/fixture subjects.

Cargo is the only authority allowed to decide whether a committed lockfile
matches a manifest plus its all-features dependency graph. Targeted recovery
publishes only complete Cargo-generated lockfiles after canonical verification.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Iterable

REGISTRY_VALIDATOR_PATH = Path(__file__).with_name("validate-workload-registry.py")
SPEC = importlib.util.spec_from_file_location(
    "workload_registry_validator", REGISTRY_VALIDATOR_PATH
)
assert SPEC and SPEC.loader
registry_validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(registry_validator)


class CargoLockError(ValueError):
    pass


def canonical_subjects(root: Path) -> tuple[dict, ...]:
    """Return every registry subject that owns a committed Cargo.lock contract."""
    try:
        result = registry_validator.validate_repository(root)
    except registry_validator.RegistryError as exc:
        raise CargoLockError(f"registry validation failed: {exc}") from exc

    # Reserved top-level Cargo projects are intentionally excluded: by contract
    # they are not validation subjects and may not yet own a committed lockfile.
    return tuple(result["workloads"]) + tuple(result["fixtures"])


def resolve_subject(root: Path, name: str) -> dict:
    matches = [entry for entry in canonical_subjects(root) if entry["name"] == name]
    if len(matches) != 1:
        raise CargoLockError(f"{name!r} is not one canonical workload/fixture subject")
    return matches[0]


def cargo_metadata_command(
    manifest: Path,
    *,
    cargo_bin: str,
    locked: bool,
) -> list[str]:
    # Full dependency resolution is intentional. Do not add --no-deps here:
    # it can accept a stale lockfile when a newly enabled optional dependency
    # is absent from the resolved graph, while downstream --locked consumers
    # such as cargo-deny correctly reject the same lockfile.
    command = [
        cargo_bin,
        "metadata",
        "--manifest-path",
        str(manifest),
        "--all-features",
        "--format-version",
        "1",
    ]
    if locked:
        command.insert(2, "--locked")
    return command


def _require_regular(path: Path, label: str) -> None:
    if not path.is_file() or path.is_symlink():
        raise CargoLockError(f"{label} must be a regular file: {path}")


def _diagnostic(completed: subprocess.CompletedProcess[str]) -> str:
    stderr = (completed.stderr or "").strip()
    stdout = (completed.stdout or "").strip()
    detail = stderr or stdout or f"cargo exited {completed.returncode}"
    lines = detail.splitlines()
    return "\n".join(lines[-12:])


def check_subject(root: Path, entry: dict, *, cargo_bin: str = "cargo") -> None:
    workload_dir = root / entry["path"]
    manifest = workload_dir / "Cargo.toml"
    lockfile = workload_dir / "Cargo.lock"
    _require_regular(manifest, f"{entry['name']} Cargo.toml")
    _require_regular(lockfile, f"{entry['name']} Cargo.lock")

    command = cargo_metadata_command(manifest, cargo_bin=cargo_bin, locked=True)
    completed = subprocess.run(
        command,
        cwd=workload_dir,
        env=recovery_environment(),
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise CargoLockError(
            f"{entry['name']}: Cargo.lock is not resolver-consistent with "
            "Cargo.toml under --all-features. Never hand-edit the lockfile; "
            f"run this script's refresh command. Cargo diagnostic:\n{_diagnostic(completed)}"
        )


def check_all(
    root: Path,
    entries: Iterable[dict],
    *,
    cargo_bin: str = "cargo",
) -> None:
    failures: list[str] = []
    for entry in entries:
        try:
            check_subject(root, entry, cargo_bin=cargo_bin)
            print(f"cargo-lock ok: {entry['name']}")
        except CargoLockError as exc:
            failures.append(str(exc))
    if failures:
        raise CargoLockError("\n\n".join(failures))


def refresh_subject(root: Path, entry: dict, *, cargo_bin: str = "cargo") -> None:
    workload_dir = root / entry["path"]
    manifest = workload_dir / "Cargo.toml"
    _require_regular(manifest, f"{entry['name']} Cargo.toml")

    # Deliberately omit --locked: Cargo itself owns the complete lockfile
    # mutation needed by this manifest's all-features graph.
    command = cargo_metadata_command(manifest, cargo_bin=cargo_bin, locked=False)
    completed = subprocess.run(
        command,
        cwd=workload_dir,
        env=recovery_environment(),
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise CargoLockError(
            f"{entry['name']}: Cargo could not refresh the dependency graph:\n"
            f"{_diagnostic(completed)}"
        )

    # Prove the resulting file is immediately consumable by reproducible
    # --locked callers before reporting success.
    check_subject(root, entry, cargo_bin=cargo_bin)
    print(f"cargo-lock refreshed and verified: {entry['name']}")


PACKAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
PACKAGE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.+-]+)?")


def load_authority(filename: str):
    spec = importlib.util.spec_from_file_location(
        filename, Path(__file__).with_name(filename + ".py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_selector(value: str) -> tuple[str, str | None]:
    name, separator, version = value.partition("@")
    if not PACKAGE_NAME.fullmatch(name) or (
        separator and not PACKAGE_VERSION.fullmatch(version)
    ):
        raise CargoLockError(f"invalid package selector {value!r}; use name or name@locked-version")
    return name, version if separator else None


def lock_records(path: Path) -> dict[tuple[str, str, str], dict]:
    _require_regular(path, "Cargo.lock")
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    records = {}
    for record in doc.get("package", []):
        identity = (record["name"], record["version"], record.get("source", ""))
        if identity in records:
            raise CargoLockError(f"{path}: duplicate package identity {identity!r}")
        records[identity] = record
    return records


def update_plan(root: Path, entries: Iterable[dict], selectors: list[str], provenance) -> dict[str, list[str]]:
    parsed = [parse_selector(value) for value in selectors]
    if len(set(parsed)) != len(parsed) or not parsed:
        raise CargoLockError("provide unique package selectors")
    if any(provenance.is_first_party(name) for name, _ in parsed):
        raise CargoLockError("first-party framework updates require separate qualification")
    found = set()
    plan = {}
    for entry in entries:
        records = lock_records(root / entry["path"] / "Cargo.lock")
        selected = []
        for selector, (name, version) in zip(selectors, parsed, strict=True):
            matches = [key for key in records if key[0] == name and (version is None or key[1] == version)]
            if not matches:
                continue
            if len(matches) != 1:
                raise CargoLockError(f"{entry['name']}: ambiguous {selector!r}; specify name@locked-version")
            key = matches[0]
            if key[2] not in provenance.CRATES_IO_SOURCES:
                raise CargoLockError(f"{entry['name']}: {selector!r} is not a crates.io package")
            precise = f"{key[0]}@{key[1]}"
            if precise in selected:
                raise CargoLockError(f"{entry['name']}: overlapping selectors for {precise}")
            selected.append(precise)
            found.add(selector)
        if selected:
            plan[entry["name"]] = selected
    missing = set(selectors) - found
    if missing:
        raise CargoLockError(f"no canonical lockfile match for {sorted(missing)}")
    return plan


def verify_update_delta(before: dict, after: dict, selected: list[str], allowed: set[str], provenance) -> list[str]:
    selected_names = {parse_selector(value)[0] for value in selected}
    authorized = selected_names | allowed
    changes = []
    for identity in sorted(before.keys() | after.keys()):
        previous, current = before.get(identity), after.get(identity)
        if previous == current:
            continue
        name, version, source = identity
        if provenance.is_first_party(name):
            raise CargoLockError(f"first-party lock record changed: {identity!r}")
        if name not in authorized or source not in provenance.CRATES_IO_SOURCES:
            raise CargoLockError(
                f"unexpected lock record change: {identity!r}; review and explicitly authorize required transitive packages"
            )
        if previous is not None and current is not None and previous.get("checksum") != current.get("checksum"):
            raise CargoLockError(f"checksum changed for unchanged package identity: {identity!r}")
        # A version-qualified selector must not silently update a second version
        # of the same crate. New versions are admitted only from Cargo's resolver.
        if previous is not None and name in selected_names and name not in allowed:
            if f"{name}@{version}" not in selected:
                raise CargoLockError(f"unselected locked version changed: {name}@{version}")
        action = "added" if previous is None else "removed" if current is None else "changed"
        changes.append(f"{action}: {name}@{version}")
    return changes


# Git commands (including Cargo's Git children) must resolve the intended
# checkout from cwd, not an inherited hook/worktree/index context. Preserve
# normal environment, authentication and user Git configuration files.
GIT_CONTEXT_VARIABLES = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_QUARANTINE_PATH",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
    "GIT_CONFIG",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
})


def recovery_environment() -> dict[str, str]:
    return {
        key: value for key, value in os.environ.items()
        if key not in GIT_CONTEXT_VARIABLES
        and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
    }


def run_checked(command: list[str], cwd: Path) -> str:
    result = subprocess.run(
        command, cwd=cwd, env=recovery_environment(),
        text=True, capture_output=True, check=False,
    )
    if result.returncode:
        raise CargoLockError(f"{' '.join(command)} failed:\n{_diagnostic(result)}")
    return result.stdout


def require_clean_checkout(root: Path) -> str:
    root = root.resolve()
    if Path(run_checked(["git", "rev-parse", "--show-toplevel"], root).strip()).resolve() != root:
        raise CargoLockError("update requires the Git repository root")
    if run_checked(["git", "status", "--porcelain=v1", "--untracked-files=all"], root):
        raise CargoLockError("update requires a clean checkout (including index and untracked files)")
    return run_checked(["git", "rev-parse", "HEAD"], root).strip()


def update_subject(root: Path, entry: dict, selected: list[str], *, cargo_bin: str = "cargo") -> None:
    manifest = root / entry["path"] / "Cargo.toml"
    command = [cargo_bin, "update", "--manifest-path", str(manifest)]
    for package in selected:
        command.extend(["-p", package])
    print(run_checked(command, manifest.parent), end="")
    refresh_subject(root, entry, cargo_bin=cargo_bin)


def changed_paths(root: Path) -> set[str]:
    tracked = run_checked(["git", "diff", "--name-only", "-z", "HEAD", "--"], root)
    untracked = run_checked(["git", "ls-files", "--others", "--exclude-standard", "-z"], root)
    return set(tracked.split("\0") + untracked.split("\0")) - {""}


def atomic_bytes(path: Path, content: bytes) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".cargo-lock-recovery-")
    temporary = Path(filename)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        temporary.chmod(mode)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def publish_locks(root: Path, head: str, originals: dict[str, bytes], replacements: dict[str, bytes]) -> None:
    if require_clean_checkout(root) != head:
        raise CargoLockError("checkout changed during recovery; refusing to publish")
    for path, original in originals.items():
        _require_regular(root / path, path)
        if (root / path).read_bytes() != original:
            raise CargoLockError(f"original lockfile changed: {path}")
    written = []
    try:
        for path, content in replacements.items():
            atomic_bytes(root / path, content)
            written.append(path)
        if changed_paths(root) != set(replacements):
            raise CargoLockError("unexpected published change set")
    except BaseException:
        for path in reversed(written):
            # Restore only files this operation wrote, and never overwrite a
            # concurrently changed file. The checkout must remain exclusive.
            if (root / path).read_bytes() == replacements[path]:
                atomic_bytes(root / path, originals[path])
        raise


def verify_supply_chain(root: Path) -> None:
    # Use the existing authority in an isolated child environment, including
    # any Cargo/Git subprocesses or nested ecosystem hooks it invokes.
    supply = load_authority("run-supply-chain-authority")
    names = supply.canonical_real_workloads(root)
    payload = json.dumps({"include": [{"name": name} for name in names]})
    try:
        output = run_checked(
            [sys.executable, str(root / ".github/scripts/run-supply-chain-authority.py"),
             "--root", str(root), "--discover-json", payload],
            root,
        )
    except CargoLockError as exc:
        raise CargoLockError(f"supply-chain verification failed: {exc}") from exc
    print(output, end="")


def targeted_update(root: Path, selectors: list[str], allowed: list[str], *, cargo_bin: str = "cargo") -> None:
    root = root.resolve()
    for tool in (cargo_bin, "cargo-deny", "git"):
        if not shutil.which(tool):
            raise CargoLockError(f"required tool unavailable: {tool}")
    provenance = load_authority("validate-oxidebatch-provenance")
    if len(set(allowed)) != len(allowed) or any(
        not PACKAGE_NAME.fullmatch(name) or provenance.is_first_party(name) for name in allowed
    ):
        raise CargoLockError("invalid, duplicate, or first-party --allow-transitive name")
    head = require_clean_checkout(root)
    entries = canonical_subjects(root)
    plan = update_plan(root, entries, selectors, provenance)
    originals = {
        f"{entry['path']}/Cargo.lock": (root / entry["path"] / "Cargo.lock").read_bytes()
        for entry in entries if entry["name"] in plan
    }
    for name, packages in plan.items():
        print(f"targeted update {name}: {', '.join(packages)}")
    replacements = {}
    with tempfile.TemporaryDirectory(prefix="cargo-incident-recovery-") as directory:
        worktree = Path(directory) / "checkout"
        run_checked(["git", "worktree", "add", "--detach", str(worktree), head], root)
        try:
            staged_entries = canonical_subjects(worktree)
            check_all(worktree, staged_entries, cargo_bin=cargo_bin)
            for entry in staged_entries:
                if entry["name"] not in plan:
                    continue
                path = worktree / entry["path"] / "Cargo.lock"
                before = lock_records(path)
                before_metadata = tomllib.loads(path.read_text(encoding="utf-8"))
                before_metadata.pop("package", None)
                update_subject(worktree, entry, plan[entry["name"]], cargo_bin=cargo_bin)
                after = lock_records(path)
                after_metadata = tomllib.loads(path.read_text(encoding="utf-8"))
                after_metadata.pop("package", None)
                if before_metadata != after_metadata:
                    raise CargoLockError(f"{entry['name']}: unexpected lockfile metadata change")
                changes = verify_update_delta(before, after, plan[entry["name"]], set(allowed), provenance)
                for change in changes:
                    print(f"{entry['name']}: {change}")
                relative = f"{entry['path']}/Cargo.lock"
                content = path.read_bytes()
                if content != originals[relative]:
                    if not changes:
                        raise CargoLockError(f"{relative}: non-package-only lockfile change")
                    replacements[relative] = content
            if not replacements:
                raise CargoLockError("no lockfile changes; no recovery candidate produced")
            check_all(worktree, staged_entries, cargo_bin=cargo_bin)
            try:
                provenance.validate_repository(worktree)
            except provenance.ProvenanceError as exc:
                raise CargoLockError(f"provenance validation failed: {exc}") from exc
            verify_supply_chain(worktree)
            if changed_paths(worktree) != set(replacements) or any(
                (worktree / path).read_bytes() != content for path, content in replacements.items()
            ):
                raise CargoLockError("unexpected verification-time file changes")
        finally:
            run_checked(["git", "worktree", "remove", "--force", str(worktree)], root)
    publish_locks(root, head, originals, replacements)
    print("targeted Cargo recovery verified; review git diff and submit a normal PR (nothing committed)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="repository root",
    )
    parser.add_argument(
        "--cargo-bin",
        default="cargo",
        help="Cargo executable (primarily for contract tests)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_parser = subparsers.add_parser("check")
    check_parser.add_argument(
        "--name",
        action="append",
        default=[],
        help="check only this canonical workload/fixture; repeatable",
    )

    refresh_parser = subparsers.add_parser("refresh")
    refresh_parser.add_argument(
        "--name",
        required=True,
        help="canonical workload/fixture whose lockfile Cargo should refresh",
    )

    update_parser = subparsers.add_parser("update", help="prepare a verified lock-only incident recovery")
    update_parser.add_argument("--package", action="append", required=True, help="name or name@locked-version; repeatable")
    update_parser.add_argument("--allow-transitive", action="append", default=[], help="explicit additional crate name allowed to change; repeatable")

    args = parser.parse_args()
    root = args.root.resolve()

    try:
        if args.command == "check":
            if args.name:
                entries = tuple(resolve_subject(root, name) for name in args.name)
            else:
                entries = canonical_subjects(root)
            check_all(root, entries, cargo_bin=args.cargo_bin)
        elif args.command == "refresh":
            entry = resolve_subject(root, args.name)
            refresh_subject(root, entry, cargo_bin=args.cargo_bin)
        else:
            targeted_update(root, args.package, args.allow_transitive, cargo_bin=args.cargo_bin)
    except (CargoLockError, OSError, ValueError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
