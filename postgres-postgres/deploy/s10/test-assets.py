#!/usr/bin/env python3
import json
import os
import re
import shlex
import shutil
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import tomllib

ASSET_ROOT = Path(__file__).resolve().parent
WORKLOAD_ROOT = ASSET_ROOT.parent.parent
INSTALL = ASSET_ROOT / "install.sh"
SYSTEM_SH = shutil.which("sh")
if SYSTEM_SH is None:
    raise RuntimeError("repository-side S10 asset tests require sh on PATH")
SYSTEM_SH = str(Path(SYSTEM_SH).resolve())
SYSTEM_PS = shutil.which("ps")
if SYSTEM_PS is None:
    raise RuntimeError("repository-side S10 asset tests require ps on PATH")
SYSTEM_PS = str(Path(SYSTEM_PS).resolve())


def write_executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def run(args, *, env=None, expected=0):
    result = subprocess.run(
        [str(value) for value in args],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != expected:
        raise AssertionError(
            f"command {args!r} returned {result.returncode}, expected {expected}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def install_source_fixture(root: Path):
    """Snapshot working-tree inputs in a temporary repository and commit the fixture."""
    fixture = root / "source"
    workload = fixture / WORKLOAD_ROOT.name
    deploy = workload / "deploy" / "s10"
    shutil.copytree(ASSET_ROOT, deploy, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("Cargo.toml", "Cargo.lock"):
        shutil.copy2(WORKLOAD_ROOT / name, workload / name)
    validator = Path(".github/scripts/validate-oxidebatch-provenance.py")
    (fixture / validator).parent.mkdir(parents=True)
    shutil.copy2(WORKLOAD_ROOT.parent / validator, fixture / validator)
    for source, destination in ((WORKLOAD_ROOT.parent, fixture), (WORKLOAD_ROOT, workload)):
        if (source / ".cargo").is_dir():
            shutil.copytree(source / ".cargo", destination / ".cargo")

    def git(*args):
        return run(["git", "-C", fixture, *args]).stdout.strip()

    def revision(message):
        git("add", ".")
        git("commit", "-qm", message)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("config", "commit.gpgsign", "false")
    return fixture, workload, deploy, git, revision


def test_python_capability_precedes_deployment() -> None:
    with tempfile.TemporaryDirectory(prefix="oxide-s10-python-") as temp:
        root = Path(temp).resolve()
        fake = root / "fake"
        binary = fake / "workload"
        write_executable(binary, f"#!{SYSTEM_SH}\nexit 0\n")
        write_executable(fake / "python3", f"#!{SYSTEM_SH}\necho unusable interpreter >&2\nexit 1\n")
        server, services = root / "server", root / "services"
        result = run(
            [SYSTEM_SH, INSTALL, "--repo-sha", "a" * 40,
             "--workload-bin", binary, "--controller-bin", binary,
             "--server-root", server, "--service-root", services, "--shell-bin", SYSTEM_SH],
            env={**os.environ, "PATH": str(fake) + os.pathsep + os.environ["PATH"]},
            expected=69,
        )
        assert "Python 3.11+ is required" in result.stderr
        assert not server.exists() and not services.exists()


def campaign_config(server_root: Path, campaign_id: str) -> Path:
    path = (
        server_root
        / "config"
        / "oxide-batch-workloads"
        / "postgres-postgres-endurance"
        / "campaign.env"
    )
    path.write_text(
        "DATABASE_URL='postgresql://u0_a1510@127.0.0.1/postgres_postgres_workload'\n"
        f"OXIDE_CAMPAIGN_ID='{campaign_id}'\n"
        "OXIDE_SAMPLE_INTERVAL_MS='1000'\n",
        encoding="utf-8",
    )
    path.chmod(0o600)
    return path


def disk_guard(server_root: Path, body: str) -> Path:
    path = server_root / "scripts" / "disk-guard.sh"
    write_executable(path, f"#!{SYSTEM_SH}\n" + body)
    return path


def test_static_contract() -> None:
    rotation = (ASSET_ROOT / "svlogd.config").read_text(encoding="utf-8").splitlines()
    assert rotation == ["s8388608", "n16"]
    size = int(rotation[0][1:])
    count = int(rotation[1][1:])
    assert size == 8 * 1024 * 1024
    assert count == 16
    assert size * count == 128 * 1024 * 1024

    service_log = (ASSET_ROOT / "service" / "log" / "run").read_text(encoding="utf-8")
    assert 'svlogd -tt "$OXIDE_LOG_ROOT"' in service_log
    assert "OXIDE_EVIDENCE_ROOT" not in service_log

    service_run = (ASSET_ROOT / "service" / "run").read_text(encoding="utf-8")
    assert '"$release_root/bin/device-control" campaign' in service_run

    install_script = INSTALL.read_text(encoding="utf-8")
    assert "--shell-bin" in install_script
    readme = (ASSET_ROOT / "README.md").read_text(encoding="utf-8")
    assert "sh ./deploy/s10/install.sh" in readme

    control = (ASSET_ROOT / "bin" / "device-control").read_text(encoding="utf-8")
    assert '"$sv_bin" once "$release_root/service"' in control
    assert '"$sv_bin" up "$service_path"' not in control
    assert "clear-stale" in control
    assert "--pre-iteration-guard" in control
    assert "indeterminate:%s" in control
    assert "Operation not permitted" in control
    assert "Permission denied" in control
    assert "process absence is not proven" in control
    assert "BLOCK" in control and "ALLOW" in control

    guarded = (WORKLOAD_ROOT / "src" / "endurance" / "guarded_batch.rs").read_text(
        encoding="utf-8"
    )
    assert ".stdout(Stdio::inherit())" in guarded
    assert ".stderr(Stdio::inherit())" in guarded

    executable_assets = "\n".join(
        path.read_text(encoding="utf-8")
        for path in [
            ASSET_ROOT / "install.sh",
            ASSET_ROOT / "bin" / "device-control",
            ASSET_ROOT / "service" / "run",
            ASSET_ROOT / "service" / "log" / "run",
        ]
    )
    for forbidden in [
        "postgres-postgres -- reset",
        "TRUNCATE ",
        "DELETE FROM oxide_batch",
        'rm -rf "$OXIDE_EVIDENCE_ROOT"',
    ]:
        assert forbidden not in executable_assets
    assert "192.168." not in executable_assets
    assert "R3CM70F42SH" not in executable_assets


def test_install_guard_lifecycle_and_controller_propagation() -> None:
    with tempfile.TemporaryDirectory(prefix="oxide-s10-deploy-") as temp:
        root = Path(temp).resolve()
        _, workload_root, deploy, _, revision = install_source_fixture(root)
        repo_sha = revision("Lifecycle fixture")
        server_root = root / "server"
        service_root = root / "services"
        fake_bin = root / "fake"
        workload = fake_bin / "postgres-postgres"
        controller = fake_bin / "postgres-postgres-endurancectl"
        fake_sv = fake_bin / "sv"
        sv_args = root / "sv-args.txt"
        controller_args = root / "controller-args.txt"

        write_executable(workload, f"#!{SYSTEM_SH}\nexit 0\n")
        write_executable(
            controller,
            f"#!{SYSTEM_SH}\n"
            'printf "%s\\n" "$@" > "$FAKE_CONTROLLER_ARGS"\n'
            'printf "planned-child-sigkill-handled\\n"\n'
            'exit "${FAKE_CONTROLLER_EXIT:-0}"\n',
        )
        write_executable(
            fake_sv,
            f"#!{SYSTEM_SH}\n"
            'printf "%s\\n" "$@" > "$FAKE_SV_ARGS"\n'
            'exit "${FAKE_SV_EXIT:-0}"\n',
        )
        disk_guard(server_root, "echo ALLOW\nexit 0\n")

        run(
            [
                SYSTEM_SH,
                deploy / "install.sh",
                "--repo-sha",
                repo_sha,
                "--workload-bin",
                workload,
                "--controller-bin",
                controller,
                "--server-root",
                server_root,
                "--service-root",
                service_root,
                "--shell-bin",
                SYSTEM_SH,
            ]
        )

        deployment_base = (
            server_root / "workloads" / "oxide-batch-workloads" / "postgres-postgres"
        )
        release = deployment_base / "releases" / repo_sha
        current = deployment_base / "current"
        service = service_root / "oxide-batch-postgres-endurance"
        evidence_root = server_root / "evidence" / "oxide-batch-workloads"
        log_root = (
            server_root
            / "logs"
            / "oxide-batch-workloads"
            / "postgres-postgres-endurance"
        )
        state_root = (
            server_root
            / "data"
            / "oxide-batch-workloads"
            / "postgres-postgres-endurance"
        )

        assert current.is_symlink()
        assert current.resolve() == release.resolve()
        assert service.is_symlink()
        assert os.readlink(service) == str(release / "service")
        assert service.resolve() == (release / "service").resolve()
        assert (release / "service" / "down").is_file()
        installed_shell_assets = [
            release / "bin" / "device-control",
            release / "bin" / "pre-iteration-guard",
            release / "service" / "run",
            release / "service" / "log" / "run",
        ]
        for asset in installed_shell_assets:
            first_line = asset.read_text(encoding="utf-8").splitlines()[0]
            assert first_line == f"#!{SYSTEM_SH}"
            assert "/usr/bin/env" not in first_line
        assert list(evidence_root.iterdir()) == []
        assert (log_root / "config").read_text(encoding="utf-8") == "s8388608\nn16\n"

        manifest = json.loads((release / "deployment.json").read_text(encoding="utf-8"))
        assert manifest["schema"] == "oxide-batch-workloads.s10-deployment"
        assert manifest["repository_sha"] == repo_sha
        locked = next(
            entry for entry in tomllib.loads((workload_root / "Cargo.lock").read_text())["package"]
            if entry["name"] == "oxide-batch"
        )
        assert manifest["schema_version"] == 2
        assert manifest["oxide_batch_version"] == locked["version"]
        assert manifest["oxide_batch_registry_source"] == locked["source"]
        assert manifest["binary_provenance"] == "operator-supplied; build not attested"
        assert len(manifest["cargo_lock_sha256"]) == 64
        assert manifest["oxide_batch_features"] == ["postgres"]
        assert manifest["shell_binary"] == SYSTEM_SH
        assert len(manifest["workload_sha256"]) == 64
        assert len(manifest["controller_sha256"]) == 64

        config = campaign_config(server_root, "devicefixture")
        assert stat.S_IMODE(config.stat().st_mode) == 0o600

        pre_guard = current / "bin" / "pre-iteration-guard"
        allow = run([pre_guard])
        assert "disk-guard allow campaign=devicefixture" in allow.stdout

        disk_guard(server_root, "echo BLOCK\nexit 0\n")
        blocked = run([pre_guard], expected=75)
        assert "disk-guard blocked campaign=devicefixture" in blocked.stderr

        disk_guard(server_root, "echo MAYBE\nexit 0\n")
        unknown = run([pre_guard], expected=70)
        assert "failing closed" in unknown.stderr

        disk_guard(server_root, "echo ALLOW\nexit 23\n")
        failed = run([pre_guard], expected=23)
        assert "disk-guard error campaign=devicefixture exit=23" in failed.stderr

        disk_guard(server_root, "echo ALLOW\nexit 0\n")
        env = os.environ.copy()
        env["FAKE_CONTROLLER_ARGS"] = str(controller_args)
        env["FAKE_CONTROLLER_EXIT"] = "42"
        controller_result = run(
            [current / "bin" / "device-control", "campaign"],
            env=env,
            expected=42,
        )
        assert "planned-child-sigkill-handled" in controller_result.stdout
        assert not (state_root / "controller.pid").exists()

        args = controller_args.read_text(encoding="utf-8").splitlines()
        assert args[0] == "run-campaign"
        assert args[args.index("--evidence-root") + 1] == str(evidence_root)
        assert args[args.index("--campaign-id") + 1] == "devicefixture"
        assert args[args.index("--pre-iteration-guard") + 1] == str(release / "bin" / "pre-iteration-guard")

        env["FAKE_CONTROLLER_EXIT"] = "0"
        run([current / "bin" / "device-control", "campaign"], env=env)

        campaign_config(server_root, "../escape")
        unsafe = run(
            [current / "bin" / "device-control", "campaign"],
            env=env,
            expected=64,
        )
        assert "safe path component" in unsafe.stderr
        campaign_config(server_root, "devicefixture")

        (state_root / "controller.pid").write_text("999999999\n", encoding="utf-8")
        lifecycle_env = os.environ.copy()
        lifecycle_env["OXIDE_SV_BIN"] = str(fake_sv)
        lifecycle_env["FAKE_SV_ARGS"] = str(sv_args)

        refused = run(
            [current / "bin" / "device-control", "start"],
            env=lifecycle_env,
            expected=69,
        )
        assert "clear-stale explicitly" in refused.stderr

        run([current / "bin" / "device-control", "clear-stale"], env=lifecycle_env)
        assert not (state_root / "controller.pid").exists()

        run([current / "bin" / "device-control", "start"], env=lifecycle_env)
        assert sv_args.read_text(encoding="utf-8").splitlines() == [
            "once",
            str(release / "service"),
        ]

        status = run(
            [current / "bin" / "device-control", "status"],
            env=lifecycle_env,
        )
        assert "controller_pid_state=none" in status.stdout

        lock = deployment_base / ".install.lock"
        lock.mkdir()
        try:
            for action in ("start", "campaign"):
                denied = run([current / "bin" / "device-control", action],
                             env=lifecycle_env, expected=69)
                assert "deployment or another controller start" in denied.stderr
                assert not (state_root / "controller.pid").exists()
                assert sv_args.read_text().splitlines() == ["status", str(service)]
        finally:
            lock.rmdir()

        indeterminate_pid = "999999998"
        fake_ps = fake_bin / "ps"
        write_executable(
            fake_ps,
            f"#!{SYSTEM_SH}\n"
            f'if [ "$1" = "-p" ] && [ "$2" = "{indeterminate_pid}" ]; then exit 0; fi\n'
            f'exec "{SYSTEM_PS}" "$@"\n',
        )
        (state_root / "controller.pid").write_text(
            f"{indeterminate_pid}\n",
            encoding="utf-8",
        )
        indeterminate_env = lifecycle_env.copy()
        indeterminate_env["PATH"] = (
            str(fake_bin) + os.pathsep + indeterminate_env.get("PATH", "")
        )

        indeterminate_status = run(
            [current / "bin" / "device-control", "status"],
            env=indeterminate_env,
        )
        assert (
            f"controller_pid_state=indeterminate:{indeterminate_pid}"
            in indeterminate_status.stdout
        )

        indeterminate_start = run(
            [current / "bin" / "device-control", "start"],
            env=indeterminate_env,
            expected=69,
        )
        assert "process ownership is not proven clear" in indeterminate_start.stderr

        indeterminate_clear = run(
            [current / "bin" / "device-control", "clear-stale"],
            env=indeterminate_env,
            expected=69,
        )
        assert "process absence is not proven" in indeterminate_clear.stderr
        assert (state_root / "controller.pid").read_text(encoding="utf-8") == (
            f"{indeterminate_pid}\n"
        )
        (state_root / "controller.pid").unlink()


def test_immutable_release_and_guarded_activation() -> None:
    with tempfile.TemporaryDirectory(prefix="oxide-s10-immutable-") as temp:
        root = Path(temp).resolve()
        fixture, workload_folder, deploy, git, revision = install_source_fixture(root)
        first = revision("Initial fixture")
        server = root / "server"
        services = root / "services"
        fake = root / "fake"
        binary, controller, sv = (fake / entry for entry in ("workload", "controller", "sv"))
        for file in (binary, controller):
            write_executable(file, f"#!{SYSTEM_SH}\nexit 0\n")
        write_executable(
            sv,
            f"#!{SYSTEM_SH}\n"
            'test "$1" = status || exit 66\n'
            'test "${FAKE_SV_MODE:-}" != unknown || exit 1\n'
            'if test "${FAKE_SV_MODE:-}" = pending; then printf "down: fixture, want up; run: log\n"; exit 0; fi\n'
            'printf "%s: fixture; run: log\n" "${FAKE_SV_MODE:-down}"\n',
        )
        base_env = os.environ.copy()
        base_env["PATH"] = str(fake) + os.pathsep + base_env["PATH"]

        def install(commit, expected=0, mode="down", publish_failure=False, mask="022"):
            return run(
                [SYSTEM_SH, "-c", 'umask "$1"; shift; exec "$@"', "s10-fixture", mask,
                 SYSTEM_SH, deploy / "install.sh", "--repo-sha", commit,
                 "--workload-bin", binary, "--controller-bin", controller,
                 "--server-root", server, "--service-root", services, "--shell-bin", SYSTEM_SH],
                env={**base_env, "FAKE_SV_MODE": mode, "FAIL_PUBLISH": str(int(publish_failure))},
                expected=expected,
            )

        install(first)
        base = server / "workloads" / "oxide-batch-workloads" / "postgres-postgres"
        old = base / "releases" / first
        current = base / "current"
        service = services / "oxide-batch-postgres-endurance"
        config = (server / "config" / "oxide-batch-workloads" /
                  "postgres-postgres-endurance" / "campaign.env")
        config.write_text("# operator setting\n")
        manifest = old / "deployment.json"
        original_manifest = manifest.read_bytes()
        original_time = manifest.stat().st_mtime_ns
        original_workload = (old / "bin" / "postgres-postgres").read_bytes()

        assert "deployment_unchanged=" in install(first, mode="run", mask="077").stdout
        assert stat.S_IMODE((old / "service" / "down").stat().st_mode) == 0o644
        for supervisor in (old / "service" / "supervise", old / "service" / "log" / "supervise"):
            supervisor.mkdir()
            (supervisor / "status").write_text("synthetic supervisor state")
        assert "deployment_unchanged=" in install(first, mode="run").stdout
        extra = old / "bin" / "unexpected"
        extra.write_text("unmanaged")
        assert "unexpected path: bin/unexpected" in install(first, expected=1).stderr
        extra.unlink()
        assert manifest.stat().st_mtime_ns == original_time
        assert config.read_text() == "# operator setting\n"

        write_executable(binary, f"#!{SYSTEM_SH}\nexit 42\n")
        assert "different" in install(first, expected=1).stderr
        assert manifest.read_bytes() == original_manifest
        assert (old / "bin" / "postgres-postgres").read_bytes() == original_workload
        assert current.resolve() == old and service.resolve() == old / "service"

        binary.write_bytes(original_workload)
        legacy = json.loads(original_manifest)
        legacy["schema_version"] = 1
        manifest.write_text(json.dumps(legacy))
        assert "legacy deployment record" in install(first, expected=1).stderr
        assert json.loads(manifest.read_text())["schema_version"] == 1
        manifest.write_bytes(original_manifest)

        (base / ".install.lock").mkdir()
        assert "already locked" in install(first, expected=69).stderr
        assert (base / ".install.lock").is_dir()
        (base / ".install.lock").rmdir()
        assert "does not match" in install("f" * 40, expected=1).stderr
        (workload_folder / "Cargo.toml").write_text("dirty")
        assert "must be clean" in install(first, expected=1).stderr
        git("checkout", "--", f"{WORKLOAD_ROOT.name}/Cargo.toml")
        manifest_path = workload_folder / "Cargo.toml"
        original = manifest_path.read_text()
        direct = tomllib.loads(original)["dependencies"]["oxide-batch"]
        shorthand, replaced = re.subn(
            r"^oxide-batch\s*=.*$", f'oxide-batch = "{direct["version"]}"',
            original, count=1, flags=re.MULTILINE,
        )
        assert replaced == 1
        manifest_path.write_text(shorthand)
        shorthand_sha = revision("Unsupported shorthand fixture")
        refused = install(shorthand_sha, expected=1)
        assert "requires a direct oxide-batch dependency with the postgres feature" in refused.stderr
        assert "Traceback" not in refused.stderr
        manifest_path.write_text(original)
        (fixture / "build-note").write_text("next locked revision\n")
        second = revision("Next fixture")
        target = base / "releases" / second
        marker = server / "data" / "oxide-batch-workloads" / "postgres-postgres-endurance" / "controller.pid"
        marker.write_text("999999999\n")
        assert "PID marker exists" in install(second, expected=69).stderr
        marker.unlink()
        marker_file = old / "etc" / "cutover-lock-v1"
        marker_file.unlink()
        assert "quiesce and unregister" in install(second, expected=69).stderr
        assert current.resolve() == old and service.resolve() == old / "service"
        assert not target.exists()
        marker_file.touch(mode=0o644)
        marker_file.chmod(0o644)
        assert "not confirmed down" in install(second, expected=69, mode="run").stderr
        assert "pending controller start" in install(second, expected=69, mode="pending").stderr
        assert "not both verified" in install(second, expected=69, mode="unknown").stderr
        assert current.resolve() == old and service.resolve() == old / "service"
        assert not target.exists()

        install(second)
        assert current.resolve() == target and service.resolve() == target / "service"
        for action in ("start", "campaign"):
            denied = run([old / "bin" / "device-control", action], env=base_env, expected=69)
            assert "not the selected, registered release" in denied.stderr
        assert manifest.read_bytes() == original_manifest
        assert config.read_text() == "# operator setting\n"
        assert not list((base / "releases").glob(".stage.*"))
        assert not (base / ".install.lock").exists()
        assert not (base / ".publish-pending").exists()
        assert "deployment_unchanged=" in install(second, mode="run").stdout

        # Execute the actual pointer publisher, but fail the service-pointer
        # replace inside this isolated synthetic filesystem only.
        real_python = shlex.quote(sys.executable)
        fault = fake / "fail-publish.py"
        fault.write_text("""import os, pathlib, runpy, subprocess, sys
script, command, release, current, service = sys.argv[1:]
old_control = pathlib.Path(current).resolve() / "bin" / "device-control"
for action in ("start", "campaign"):
    denied = subprocess.run([old_control, action], text=True, capture_output=True, timeout=2)
    assert denied.returncode == 69 and "incomplete" in denied.stderr, denied

real_replace = os.replace
def fail_service_replace(source, target):
    if os.fspath(target) == service:
        raise OSError("fixture: service pointer write failed")
    real_replace(source, target)
os.replace = fail_service_replace
sys.argv = sys.argv[1:]
runpy.run_path(script, run_name="__main__")
""", encoding="utf-8")
        write_executable(
            fake / "python3",
            f"#!{SYSTEM_SH}\n"
            'if [ "${FAIL_PUBLISH:-0}" = 1 ] && [ "${2-}" = publish-links ]; then\n'
            f'  exec {real_python} {shlex.quote(str(fault))} "$@"\n'
            f'fi\nexec {real_python} "$@"\n',
        )
        (fixture / "build-note").write_text("third locked revision\n")
        third = revision("Publication failure fixture")
        assert "service pointer write failed" in install(
            third, expected=1, publish_failure=True
        ).stderr
        assert current.resolve() == target and service.resolve() == target / "service"
        installed_but_inactive = base / "releases" / third
        assert (installed_but_inactive / "deployment.json").is_file()
        retried = install(third, expected=69)
        assert "publication incomplete" in retried.stderr
        assert "deployment_unchanged=" not in retried.stdout
        assert (base / ".publish-pending").read_text().strip() == third
        assert "publication incomplete" in install(second, expected=69).stderr
        assert current.resolve() == target and service.resolve() == target / "service"
        assert not list((base / "releases").glob(".stage.*"))
        assert not (base / ".install.lock").exists()



if __name__ == "__main__":
    test_static_contract()
    test_python_capability_precedes_deployment()
    test_install_guard_lifecycle_and_controller_propagation()
    test_immutable_release_and_guarded_activation()
    print("S10 deployment asset contract: PASS")
