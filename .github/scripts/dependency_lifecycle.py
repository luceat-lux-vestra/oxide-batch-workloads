"""Exact tracked dependency ownership, runner and managed-tool invariants."""
import datetime as dt
import importlib.util
import json
import re
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

ROOT_NAMES = {"Cargo.toml", "Cargo.lock", "pom.xml", "go.mod", "go.sum", "Dockerfile"}
COMPOSE = re.compile(r"(?:docker-compose|compose)(?:\.[^.]+)?\.ya?ml")
RUNNER = re.compile(r"ubuntu-\d{2}\.(?:0[1-9]|1[0-2])-arm")
STRATEGIES = {"DEPENDABOT", "CHANNEL", "UPDATE_PR", "REVIEWED_FREEZE"}


def validate(root, native, read_yaml, fail):
    root = Path(root)
    tracked = set(subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z"], text=True
    ).split("\0")) - {""}
    policy = json.loads((root / ".github/dependency-update-policy.json").read_text(encoding="utf-8"))
    entries = policy.get("entries")
    if not isinstance(entries, list) or not entries:
        fail("dependency lifecycle policy has no entries")
    ids, declaration_owner, runner_owner, native_claims = set(), {}, {}, set()
    msrv_owners, lint_owners, overlay_owners = [], [], []
    for entry in entries:
        ident, strategy = entry.get("id"), entry.get("strategy")
        if not ident or ident in ids or strategy not in STRATEGIES:
            fail("invalid/duplicate dependency lifecycle entry")
        ids.add(ident)
        paths = entry.get("source_paths", [])
        if not isinstance(paths, list) or not paths or len(set(paths)) != len(paths) or not set(paths) <= tracked:
            fail("invalid or stale exact source paths: " + ident)
        if not all(entry.get(k) for k in ("owner", "authority", "mechanism", "validation")):
            fail("missing lifecycle authority: " + ident)
        if strategy == "REVIEWED_FREEZE":
            revisit = entry.get("revisit", {})
            if not all(revisit.get(k) for k in ("review_by", "rationale", "trigger", "evidence")):
                fail("incomplete reviewed constraint: " + ident)
            if dt.date.fromisoformat(revisit["review_by"]) <= dt.datetime.now(dt.timezone.utc).date():
                fail("expired reviewed constraint: " + ident)
        provenance = entry.get("provenance", {})
        if provenance.get("selector") == "${{ matrix.msrv.version }}":
            msrv_owners.append(entry)
        if ".github/actionlint.yaml" in paths:
            lint_owners.append(entry)
        if "postgres-local-partition/benchmark/docker-compose.scale.yml" in paths:
            overlay_owners.append(entry)
        if strategy == "DEPENDABOT":
            key = (provenance.get("ecosystem"), provenance.get("directory"))
            if key not in native:
                fail("native owner absent: " + ident)
            native_claims.add(key)
        if entry["kind"] == "dependency_root":
            eco, directory = provenance.get("ecosystem"), provenance.get("directory")
            for path in paths:
                if path in declaration_owner:
                    fail("duplicate dependency declaration owner: " + path)
                declaration_owner[path] = (eco, directory, strategy)
        elif entry["kind"] == "runner":
            metadata_channel = (
                strategy == "CHANNEL" and paths == [".github/workflows/java-lts.yml"]
                and provenance == {"label": "ubuntu-latest"}
            )
            if strategy not in {"UPDATE_PR", "REVIEWED_FREEZE"} and not metadata_channel:
                fail("explicit runner needs reviewed lifecycle: " + ident)
            for path in paths:
                if path in runner_owner:
                    fail("duplicate runner owner: " + path)
                runner_owner[path] = provenance["label"]

    if set(native) != native_claims:
        fail("unreconciled native updater roots: " + str(sorted(set(native) - native_claims)))
    declarations = {p for p in tracked if PurePosixPath(p).name in ROOT_NAMES
        or COMPOSE.fullmatch(PurePosixPath(p).name)}
    # A new lock/checksum companion in an already native-managed directory
    # inherits that manifest's proven owner. New primary manifests must be
    # registered explicitly; a new lock never creates an independent owner.
    for path in sorted(declarations - set(declaration_owner)):
        manifest_name = {"Cargo.lock": "Cargo.toml", "go.sum": "go.mod"}.get(PurePosixPath(path).name)
        if manifest_name:
            manifest = str(PurePosixPath(path).with_name(manifest_name))
            inherited = declaration_owner.get(manifest)
            if inherited and inherited[2] == "DEPENDABOT":
                declaration_owner[path] = inherited
    if declarations != set(declaration_owner):
        fail("missing/stale declaration owners: " + str(sorted(declarations ^ set(declaration_owner))))
    for path, (eco, directory, strategy) in declaration_owner.items():
        relative_dir = str(PurePosixPath(path).parent)
        relative_dir = "/" if relative_dir == "." else "/" + relative_dir
        name = PurePosixPath(path).name
        valid_names = {"cargo": {"Cargo.toml", "Cargo.lock"}, "maven": {"pom.xml"},
                       "gomod": {"go.mod", "go.sum"}, "docker": {"Dockerfile"}}
        if not ((eco == "docker-compose" and COMPOSE.fullmatch(name)) or name in valid_names.get(eco, set())):
            fail("declaration ecosystem mismatch: " + path)
        if name in {"Cargo.lock", "go.sum"}:
            manifest = str(PurePosixPath(path).with_name({"Cargo.lock": "Cargo.toml", "go.sum": "go.mod"}[name]))
            if declaration_owner.get(manifest) != (eco, directory, strategy):
                fail("orphan or conflicting lock/checksum: " + path)
        if relative_dir == directory:
            continue
        if not relative_dir.startswith(directory + "/"):
            fail("dependency root directory mismatch: " + path)
        if eco == "cargo":
            workspace = tomllib.loads((root / directory.lstrip("/") / "Cargo.toml").read_text(encoding="utf-8")).get("workspace", {})
            if relative_dir.removeprefix(directory + "/") not in workspace.get("members", []):
                fail("Cargo declaration not in owning workspace: " + path)
        elif eco == "maven":
            pom = ET.parse(root / directory.lstrip("/") / "pom.xml").getroot()
            members = {node.text for node in pom.findall("./{*}modules/{*}module")}
            if relative_dir.removeprefix(directory + "/") not in members:
                fail("Maven declaration not in owning reactor: " + path)
        else:
            fail("dependency root directory mismatch: " + path)

    expected_workflows = {p for p in tracked if p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml"))}
    if expected_workflows != set(runner_owner):
        fail("missing/stale workflow runner ownership")
    count = 0
    msrv_consumers = []
    for path in sorted(expected_workflows):
        workflow = read_yaml(root / path)
        jobs = workflow.get("jobs")
        if not isinstance(jobs, dict) or not jobs:
            fail("workflow has no jobs: " + path)
        for job_name, job in jobs.items():
            if "runs-on" not in job and "uses" in job:
                continue
            runner = job.get("runs-on")
            metadata_runner = path == ".github/workflows/java-lts.yml" and runner == "ubuntu-latest"
            if not isinstance(runner, str) or runner != runner_owner[path] or not (RUNNER.fullmatch(runner) or metadata_runner):
                fail("unowned or non-native runner: " + path)
            count += 1
            for step in job.get("steps", []):
                uses = step.get("uses", "")
                if (isinstance(uses, str) and uses.startswith("dtolnay/rust-toolchain@")
                        and step.get("with", {}).get("toolchain") == "${{ matrix.msrv.version }}"):
                    msrv_consumers.append((path, job_name, job, jobs))
                if isinstance(uses, str) and uses.startswith("taiki-e/install-action@"):
                    opts = step.get("with", {})
                    if opts.get("checksum") not in (True, "true") or opts.get("fallback") != "none" or not re.fullmatch(r"(cargo-deny|sccache|zizmor)", str(opts.get("tool"))):
                        fail("unverified tool installer contract: " + path)
    validate_msrv_binding(root, tracked, msrv_owners, msrv_consumers, fail)
    validate_actionlint(root, tracked, lint_owners, runner_owner, read_yaml, fail)
    validate_scale_overlay(root, overlay_owners, declaration_owner, read_yaml, fail)
    validate_provider_inputs(root, tracked, entries, declaration_owner, read_yaml, fail)
    validate_killbill_ownership(root, tracked, entries, declaration_owner, native, fail)
    print(f"dependency lifecycle ownership: PASS ({len(declarations)} declarations, {len(expected_workflows)} workflows, {count} runner occurrences)")


def validate_msrv_binding(root, tracked, owners, consumers, fail):
    if not owners and not consumers and "workloads.json" not in tracked:
        return
    if len(owners) != 1 or len(consumers) != 1:
        fail("missing or ambiguous MSRV binding")
    owner = owners[0]
    path, name, job, jobs = consumers[0]
    provenance = owner.get("provenance", {})
    if (owner.get("strategy") != "REVIEWED_FREEZE"
            or owner.get("revisit", {}).get("constraint") != "COMPATIBILITY"
            or provenance != {"selector": "${{ matrix.msrv.version }}", "job": name}
            or path not in owner["source_paths"]):
        fail("invalid MSRV compatibility ownership")
    registry_path = "workloads.json"
    discover_path = ".github/scripts/discover-msrv-workloads.py"
    validator_path = ".github/scripts/validate-workload-registry.py"
    registry = json.loads((root / registry_path).read_text(encoding="utf-8"))
    declared = [entry for entry in registry["workloads"] + registry["fixtures"]
                if entry["msrv"]["declared"]]
    manifests = {str(PurePosixPath(entry["path"]) / "Cargo.toml") for entry in declared}
    # Include explicitly registered workspace member manifests, but never
    # infer a floor for undeclared fixtures or substitute a hardcoded version.
    for manifest in tuple(manifests):
        data = tomllib.loads((root / manifest).read_text(encoding="utf-8"))
        for member in data.get("workspace", {}).get("members", []):
            manifests.add(str(PurePosixPath(manifest).parent / member / "Cargo.toml"))
    required = manifests | {path, registry_path, discover_path, validator_path}
    if set(owner["source_paths"]) != required or not required <= tracked:
        fail("stale MSRV manifest or discovery ownership")
    discover = jobs.get("discover", {})
    steps = [step for step in discover.get("steps", []) if step.get("id") == "discover-msrv"]
    aggregate = jobs.get("workloads-msrv", {})
    primary = jobs.get("ci-shard", {})
    primary_rust = [step for step in primary.get("steps", [])
                    if str(step.get("uses", "")).startswith("dtolnay/rust-toolchain@")]
    if (len(primary_rust) != 1 or primary_rust[0].get("with", {}).get("toolchain") != "stable"):
        fail("primary workload Rust toolchain must follow stable")
    if (job.get("needs") != "discover"
            or job.get("strategy", {}).get("matrix") != "${{ fromJson(needs.discover.outputs.msrv-workloads) }}"
            or discover.get("outputs", {}).get("msrv-workloads") != "${{ steps.discover-msrv.outputs.workloads }}"
            or len(steps) != 1
            or steps[0].get("run", "").strip().splitlines() != [
                "matrix=$(python3 " + discover_path + ")",
                'echo "workloads=$matrix" >> "$GITHUB_OUTPUT"']
            or set(aggregate.get("needs", [])) != {"discover", name}):
        fail("MSRV matrix is not bound to declared manifest discovery")


def validate_actionlint(root, tracked, owners, runner_owner, read_yaml, fail):
    path = ".github/actionlint.yaml"
    if path not in tracked:
        return
    if len(owners) != 1:
        fail("missing or ambiguous actionlint label supplement owner")
    owner = owners[0]
    label = owner.get("provenance", {}).get("label")
    config = read_yaml(root / path)
    if (owner.get("strategy") != "UPDATE_PR"
            or set(owner["source_paths"]) != {path, ".github/tools/actionlint/go.mod"}
            or label not in set(runner_owner.values())
            or config != {"self-hosted-runner": {"labels": [label]}}):
        fail("actionlint supplement must match the registered GA runner only")


def validate_scale_overlay(root, owners, declaration_owner, read_yaml, fail):
    overlay_path = "postgres-local-partition/benchmark/docker-compose.scale.yml"
    if overlay_path not in declaration_owner and not owners:
        return
    if len(owners) != 1:
        fail("missing or ambiguous scale Compose overlay owner")
    owner = owners[0]
    if (owner.get("strategy") != "REVIEWED_FREEZE"
            or owner.get("revisit", {}).get("constraint") != "EVIDENCE"
            or len(owner["source_paths"]) != 1):
        fail("invalid scale Compose overlay evidence ownership")
    path = owner["source_paths"][0]
    base = str(PurePosixPath(path).parent.parent / "docker-compose.yml")
    if declaration_owner.get(base, (None, None, None))[2] != "DEPENDABOT":
        fail("scale Compose base lacks native ownership")
    overlay = read_yaml(root / path)
    base_model = read_yaml(root / base)
    services = overlay.get("services", {})
    if (set(overlay) != {"services"} or not isinstance(services, dict) or not services
            or not set(services) <= set(base_model.get("services", {}))
            or any(not isinstance(spec, dict) or set(spec) != {"command"}
                   or not isinstance(spec["command"], list) or not spec["command"]
                   or not all(isinstance(arg, str) for arg in spec["command"])
                   for spec in services.values())):
        fail("scale Compose overlay must contain only commands for native-owned base services")


def validate_provider_inputs(root, tracked, entries, declaration_owner, read_yaml, fail):
    """Check local coupled inputs, not upstream freshness or runtime execution."""
    deploy = "payment-reference/deploy/"
    oci = deploy + "longrun/compose.oci.yaml"
    lock = deploy + "third-party.lock.json"
    if oci not in tracked and lock not in tracked:
        return
    manifest = deploy + "longrun/image-manifest.py"
    docker = deploy + "payment-sandbox/Dockerfile"
    db = deploy + "killbill-db/Dockerfile"
    compose = deploy + "compose.yaml"
    publish = deploy + "longrun/publish-image.sh"
    control = deploy + "payment-sandbox/campaign-control/main.go"
    required = {oci, manifest, lock, docker, db, compose, publish, control,
                deploy + "longrun/deploy-oci.sh", ".github/workflows/payment-reference-images.yml"}
    if not required <= tracked:
        fail("missing provider input authority: " + str(sorted(required - tracked)))
    oci_owners = [entry for entry in entries if oci in entry["source_paths"]]
    sandbox_owners = [entry for entry in entries if entry.get("provenance", {}).get("component") == "payment_sandbox"
                      or entry.get("id") == "payment-sandbox-release"]
    if len(oci_owners) != 1 or len(sandbox_owners) != 1:
        fail("missing or ambiguous provider input ownership")
    owner = oci_owners[0]
    if (owner["strategy"] != "REVIEWED_FREEZE" or owner["kind"] != "dependency_root"
            or owner["source_paths"] != [oci]
            or owner.get("revisit", {}).get("constraint") != "EVIDENCE"
            or owner.get("provenance") != {"ecosystem": "docker-compose",
                 "directory": "/" + deploy + "longrun", "manifest_authority": manifest}):
        fail("invalid OCI digest consumer ownership")
    for path in (docker, db, compose):
        if declaration_owner.get(path, (None, None, None))[2] != "DEPENDABOT":
            fail("provider source image lacks native ownership: " + path)
    owner = sandbox_owners[0]
    if (owner["strategy"] != "UPDATE_PR" or owner["kind"] != "constraint"
            or "revisit" in owner
            or set(owner["source_paths"]) != {lock, docker, compose, publish, control}
            or owner.get("provenance") != {"repository": "proxynth/payment-sandbox",
                 "channel": "stable-release", "lock": lock, "component": "payment_sandbox"}):
        fail("invalid sandbox coupled release ownership")
    spec = importlib.util.spec_from_file_location("published_image_manifest", root / manifest)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    validate_oci_consumer(read_yaml(root / oci), module.EXPECTED, fail)
    validate_sandbox_inputs(
        json.loads((root / lock).read_text(encoding="utf-8"))["components"]["payment_sandbox"],
        (root / docker).read_text(encoding="utf-8"),
        read_yaml(root / compose),
        (root / publish).read_text(encoding="utf-8"),
        owner["provenance"]["repository"], fail)
    validate_postgres_inputs(
        json.loads((root / lock).read_text(encoding="utf-8"))["components"]["postgres"],
        (root / db).read_text(encoding="utf-8"),
        read_yaml(root / compose),
        (root / publish).read_text(encoding="utf-8"), fail)


def validate_postgres_inputs(component, db, compose, publish, fail):
    """Keep native Compose/Docker proposals coupled with reference evidence and publication."""
    source = component.get("image", "")
    if not isinstance(source, str) or not re.fullmatch(r"postgres:[0-9]+\.[0-9]+-bookworm", source):
        fail("PostgreSQL reference evidence must name an exact official release")
    froms = re.findall(r"^\s*FROM\s+(\S+)\s*$", db, re.M | re.I)
    if froms != [source]:
        fail("PostgreSQL DB image differs from reference evidence")
    services = compose.get("services", {})
    for name in ("gateway-db", "merchant-db"):
        service = services.get(name, {})
        if service.get("image") != source or set(service) & {"build", "extends", "provider"}:
            fail("PostgreSQL Compose service differs from reference evidence: " + name)
    service = services.get("killbill-db", {})
    if (service.get("build") != {"context": "../..", "dockerfile": "payment-reference/deploy/killbill-db/Dockerfile"}
            or set(service) & {"image", "extends", "provider"} or "include" in compose):
        fail("PostgreSQL Kill Bill DB must use its canonical Dockerfile without overrides")
    sections = re.findall(r"^  postgres\)\n(.*?)^    ;;$", publish, re.M | re.S)
    expected = '    source_image="$(python3 payment-reference/deploy/longrun/image-manifest.py postgres-source)"'
    if len(sections) != 1 or sections[0].splitlines().count(expected) != 1:
        fail("PostgreSQL publication must use the reconciled source authority")
    if len(re.findall(r"^\s*source_image=", publish, re.M)) != 1:
        fail("PostgreSQL publication has an unexpected source override")


def validate_oci_consumer(model, roles, fail):
    # PostgreSQL is shared by two DB services; the fault proxy has a distinct
    # Compose service name. All other roles bind to their own service.
    if not {"postgres", "fault-proxy"} <= set(roles):
        fail("OCI manifest missing shared service roles")
    bindings = {role: env for role, env in roles.items() if role not in {"postgres", "fault-proxy"}}
    bindings.update({"gateway-db": roles["postgres"], "merchant-db": roles["postgres"],
                     "payment-sandbox-fault-proxy": roles["fault-proxy"]})
    services = model.get("services", {})
    if (set(model) - {"name", "services", "volumes", "networks"}
            or not isinstance(services, dict) or set(services) != set(bindings)
            or len(bindings) != len(roles) + 1 or len(set(roles.values())) != len(roles)):
        fail("OCI model must contain only the published manifest service bindings")
    for name, env in bindings.items():
        service = services[name]
        if (not isinstance(service, dict) or set(service) & {"build", "extends", "provider"}
                or service.get("image") != "$" + "{" + env + ":?" + env + " must be an immutable digest reference}"):
            fail("OCI service must consume its required immutable manifest digest: " + name)


def validate_sandbox_inputs(component, docker, compose, publish, repository, fail):
    release = component.get("release", "")
    revision = component.get("source_commit", "")
    if (component.get("decision") != "ADOPT" or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", release)
            or not re.fullmatch(r"[0-9a-f]{40}", revision)):
        fail("invalid sandbox release lock")
    version = release[1:]
    active = "\n".join(line.strip() for line in docker.splitlines() if not line.lstrip().startswith("#"))
    args = {}
    for name, value in re.findall(r"^ARG (PAYMENT_SANDBOX_[A-Z_]+)=([^\n]+)$", active, re.M):
        if name in args:
            fail("duplicate sandbox build argument: " + name)
        args[name] = value
    if args != {"PAYMENT_SANDBOX_SOURCE_REPOSITORY": "https://github.com/" + repository + ".git",
                "PAYMENT_SANDBOX_SOURCE_REVISION": revision, "PAYMENT_SANDBOX_VERSION": version}:
        fail("sandbox lock and Docker build arguments differ")
    # These are physical lines of a continued Docker RUN instruction.
    # Match the literal continuation, while retaining exact hash and row counts.
    hashes = re.findall(r'^(amd64|arm64)\) expected="([0-9a-f]{64})" ;;[ \t]*\\$', active, re.M)
    expected = []
    for arch in ("amd64", "arm64"):
        asset = component.get("linux_" + arch + "_asset", {})
        digest = asset.get("sha256", "")
        if (asset.get("name") != f"payment-sandbox_{version}_linux_{arch}.tar.gz"
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            fail("invalid sandbox release asset: " + arch)
        expected.append((arch, digest))
    if hashes != expected:
        fail("sandbox lock and Docker architecture hashes differ")
    # Guard the maintained build form; runtime smoke tests the resulting
    # binary/control helper. This is not a general shell interpreter.
    required = (
        'git fetch --depth=1 origin "$PAYMENT_SANDBOX_SOURCE_REVISION"',
        'test "$(git rev-parse HEAD)" = "$PAYMENT_SANDBOX_SOURCE_REVISION"',
        'COPY campaign-control/main.go /src/cmd/payment-sandbox-campaign-control/main.go',
        'archive="payment-sandbox_$' + '{PAYMENT_SANDBOX_VERSION}_linux_$' + '{TARGETARCH}.tar.gz"',
        'url="https://github.com/' + repository + '/releases/download/v$' + '{PAYMENT_SANDBOX_VERSION}/$' + '{archive}"',
        'echo "$expected  /tmp/$archive" | sha256sum --check -',
    )
    if any(value not in active for value in required):
        fail("sandbox Docker source or checksum enforcement changed")
    service = compose.get("services", {}).get("payment-sandbox", {})
    if (service.get("build") != {"context": "./payment-sandbox"}
            or set(service) & {"image", "extends", "provider"} or "include" in compose):
        fail("sandbox Compose must use the canonical Docker build without release overrides")
    sections = re.findall(r"^  payment-sandbox\)\n(.*?)^    ;;$", publish, re.M | re.S)
    active_publish = "\n".join(line for line in publish.splitlines() if not line.lstrip().startswith("#"))
    # Only the explicitly scoped Kill Bill builder may receive a JDK selector.
    # The sandbox source/archive release must still have no build overrides.
    java_args = (
        'build_args=()\n'
        'if [ "$service" = "killbill" ]; then\n'
        '  source .github/scripts/java-lts.sh\n'
        '  select_java_lts\n'
        '  build_args=(--build-arg "JAVA_LTS_MAJOR=$JAVA_LTS_MAJOR")\n'
        'fi'
    )
    if active_publish.count(java_args) != 1:
        fail("sandbox publication lacks exact isolated Kill Bill Java build arguments")
    active_publish = active_publish.replace(java_args, "", 1)
    if (len(sections) != 1
            or 'dockerfile="payment-reference/deploy/payment-sandbox/Dockerfile"' not in sections[0]
            or 'context="payment-reference/deploy/payment-sandbox"' not in sections[0]
            or "--build-arg" in active_publish):
        fail("sandbox publication must use the canonical Docker build without release overrides")


def validate_killbill_ownership(root, tracked, entries, declaration_owner, native, fail):
    deploy = "payment-reference/deploy/"
    lock = deploy + "third-party.lock.json"
    if lock not in tracked:
        return
    docker = deploy + "killbill/Dockerfile"
    db = deploy + "killbill-db/Dockerfile"
    ddl = deploy + "killbill-db/killbill-ddl.lock"
    pom = "payment-reference/adapters/killbill-payment-sandbox/pom.xml"
    required = {lock, docker, db, ddl, pom, ".github/dependabot.yml"}
    owners = [entry for entry in entries if entry.get("id") == "killbill-ddl-source"
              or entry.get("provenance", {}).get("component") == "killbill"]
    if not required <= tracked or len(owners) != 1:
        fail("missing or ambiguous Kill Bill release ownership")
    owner = owners[0]
    if (owner["kind"] != "constraint" or owner["strategy"] != "UPDATE_PR"
            or "revisit" in owner or set(owner["source_paths"]) != required
            or owner.get("provenance") != {"repository": "killbill/killbill",
                "channel": "published-stable-release", "lock": lock, "component": "killbill"}):
        fail("invalid Kill Bill coupled release ownership")
    for path in (docker, pom, db):
        if declaration_owner.get(path, (None, None, None))[2] != "DEPENDABOT":
            fail("Kill Bill dependency root lacks native ownership: " + path)
    for path in (docker, pom):
        eco, directory, _ = declaration_owner[path]
        validate_killbill_updater(native[(eco, directory)], fail)
    components = json.loads((root / lock).read_text(encoding="utf-8"))["components"]
    validate_killbill_inputs(
        components, (root / docker).read_text(encoding="utf-8"),
        (root / db).read_text(encoding="utf-8"),
        (root / ddl).read_text(encoding="utf-8"),
        ET.parse(root / pom).getroot(), fail)


def validate_killbill_updater(entry, fail):
    # Discovery stays enabled. Compatibility is checked on the proposed change,
    # not by suppressing new versions or security updates.
    if any(entry.get(key) for key in ("ignore", "allow", "exclude-paths")):
        fail("Kill Bill native updater must not restrict dependency discovery")


def validate_killbill_inputs(components, docker, db, ddl, pom, fail):
    """Local coherence only; upstream release/ABI and runtime checks are separate."""
    component = components["killbill"]
    release = component.get("release", "")
    revision = component.get("source_commit", "")
    image = "killbill/killbill:" + release
    if (not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", release)
            or component.get("image") != image
            or component.get("source_tag") != "killbill-" + release
            or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", component.get("image_index_digest", ""))):
        fail("invalid Kill Bill release evidence")
    # The digest in the evidence record is an observation, not a build selector.
    froms = re.findall(r"^\s*FROM\s+(\S+)(?:\s+AS\s+\S+)?\s*$", docker, re.M | re.I)
    if (len(froms) != 2 or froms[-1] != image
            or froms[0] != "maven:3-eclipse-temurin-${JAVA_LTS_MAJOR}"):
        fail("Kill Bill Docker runtime must track the recorded stable release tag without a digest pin")
    java_contract = (
        "ARG JAVA_LTS_MAJOR",
        "COPY --from=plugin-build /opt/java/openjdk /opt/workloads-java",
        "ENV JAVA_HOME=/opt/workloads-java",
        "ENV JRE_HOME=/opt/workloads-java",
        'ENV PATH="/opt/workloads-java/bin:${PATH}"',
        'test "$major" = "$JAVA_LTS_MAJOR"',
        'test "$(command -v java)" = "$JAVA_HOME/bin/java"',
        "COPY payment-reference/deploy/killbill/prepare-jvm.sh /tmp/prepare-killbill-jvm.sh",
    )
    if any(value not in docker for value in java_contract):
        fail("Kill Bill wrapper must use the selected latest-LTS builder JDK")
    prepare_runs = re.findall(r"^RUN[ \t]+sh[ \t]+/tmp/prepare-killbill-jvm\.sh[^\n]*$", docker, re.M)
    if (prepare_runs != ["RUN sh /tmp/prepare-killbill-jvm.sh"]
            or re.search(r"^USER[ \t]+root[ \t]*$", docker, re.M)):
        fail("Kill Bill JVM preparation must preserve the non-root provider runtime")
    properties = pom.find("./{*}properties")
    for tag in ("maven.compiler.release", "maven.compiler.testRelease"):
        nodes = properties.findall("{*}" + tag) if properties is not None else []
        if [node.text for node in nodes] != ["${java.specification.version}"]:
            fail("Kill Bill compiler and test release must follow the selected build JDK")
    args = re.findall(r"^\s*ARG\s+KILLBILL_SOURCE_COMMIT=(\S+)\s*$", db, re.M)
    schema = components["postgres"].get("killbill_schema")
    if (args != [revision] or schema != {"source_release": release, "source_commit": revision,
            "lock_manifest": "payment-reference/deploy/killbill-db/killbill-ddl.lock"}):
        fail("Kill Bill DDL source revision differs from release evidence")
    lines = ddl.splitlines()
    if not lines or lines[0] != f"# Kill Bill {release} source commit: {revision}":
        fail("Kill Bill DDL manifest header differs from release evidence")
    paths = set()
    for line in lines[1:]:
        if not line.strip() or line.startswith("#"):
            continue
        match = re.fullmatch(r"([0-9a-f]{40}) ([A-Za-z0-9_/-]+/ddl(?:-postgresql)?\.sql)", line)
        if not match or match[2] in paths:
            fail("invalid or duplicate Kill Bill DDL manifest row")
        paths.add(match[2])
    if not paths:
        fail("empty Kill Bill DDL manifest")
    # Actual downloaded DDL blobs are checked by the DB image build. The
    # complete upstream DDL inventory and tag commit are reviewed on migration.
    if 'test "$actual" = "$expected"' not in db:
        fail("Kill Bill DDL blob verification missing")
    parent = pom.find("./{*}parent")
    coord = tuple(parent.findtext("{*}" + name) for name in ("groupId", "artifactId", "version")) if parent is not None else ()
    expected = component.get("maven_parent", {})
    if (not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", expected.get("version", ""))
            or coord != ("org.kill-bill.billing", "killbill-oss-parent", expected.get("version"))
            or expected.get("coordinate") != "org.kill-bill.billing:killbill-oss-parent"):
        fail("Kill Bill Maven parent differs from release evidence")
    # All provider APIs must remain aligned to the release parent; a newly
    # proposed explicit override needs a deliberate change to this contract.
    dependencies = pom.findall(".//{*}dependencies/{*}dependency")
    if any((node.findtext("{*}groupId") or "").startswith("org.kill-bill.")
            and node.find("{*}version") is not None for node in dependencies):
        fail("Kill Bill API versions must inherit the qualified release parent")
