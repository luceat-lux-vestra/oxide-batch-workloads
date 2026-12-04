# oxide-batch-workloads

[![GitHub Stars](https://img.shields.io/github/stars/luceat-lux-vestra/oxide-batch-workloads?style=flat&label=Stars)](https://www.star-history.com/?repos=luceat-lux-vestra%2Foxide-batch-workloads&type=date)

Independent, external consumer applications that validate published
[OxideBatch](https://github.com/luceat-lux-vestra/oxide-batch) releases —
real workloads built against the **crates.io artifact**, never a local
checkout of the framework, to answer with evidence whether a release's
public API is actually usable and what its guarantees really are.

This is separate from OxideBatch's own repository on purpose: a real
external consumer doesn't get to fix framework bugs by editing the
framework's source, and neither does this one. A defect found here becomes
an issue against `luceat-lux-vestra/oxide-batch`, never a source change in
this repository.

## Validation program

See [`ROADMAP.md`](ROADMAP.md) for the workload-driven validation program:
item I/O, processing/failure semantics, database portability, comparative
benchmarks, scalability, scheduler/orchestrator interoperability, event-driven
launch and completion feedback, control-plane/API interoperability,
observability, deployment lifecycle, configuration/security, upgrade/DR, and
extension/test-kit usability.

The roadmap describes evidence targets, not promises to embed external systems
inside OxideBatch. Specific schedulers, brokers, dashboards, secret stores, and
orchestration platforms remain external unless workload evidence demonstrates a
missing framework-neutral contract.

## PostgreSQL Compose upgrades and retained state

The five standalone workload Compose manifests (CSV, PostgreSQL-to-PostgreSQL,
local partition, payment recovery, and payment reconciliation) declare their
current database image versions in their respective `docker-compose.yml` files.
Native Dependabot owns image updates; retained campaign reports name the actual
historical environment and are not relabelled when the image changes.

A PostgreSQL major version change is **not** an in-place data-directory upgrade.
The named volume mounted at `/var/lib/postgresql` may contain the old major's
cluster, including workload and OxideBatch restart metadata. Merely switching
the image or the mount path does not migrate that cluster.

- Before changing the checkout or starting an upgraded image, identify the
  existing Compose project, image, database major and volume. Stop writers;
  keep the old image/configuration and preserve the old volume. For retained
  data, take and independently verify a PostgreSQL logical backup (including
  required roles and database objects) while the old cluster is accessible.
- For a **fresh qualification**, stop the old stack without removing volumes.
  From the selected workload directory, choose a new, unused Compose project
  name and start it with `docker compose -p <unused-project> up -d --wait`.
  The standalone manifests use project-scoped named volumes and fixed host
  ports, so the previous stack must not still occupy that port. Check that the
  new project uses a different volume and verify the actual server version
  before running that workload's migrate, seed, and validation procedures.
  This is a clean test, not proof that prior durable jobs can resume.
- For **retained state**, do not start the new server on the old data directory.
  Use PostgreSQL's supported major-upgrade procedure or restore the verified
  logical backup into a separate new cluster. Verify schema/data, roles,
  framework metadata, and workload-specific independent correctness and
  restart checks before allowing writes. Keep the old cluster for rollback
  until the new one is accepted. See the
  [official PostgreSQL upgrade documentation](https://www.postgresql.org/docs/current/upgrading.html).
- Do not run `docker compose down -v` or `docker volume rm` against a retained
  project. Some CI scripts intentionally destroy their disposable qualification
  volumes; use those scripts only with an isolated disposable environment,
  never an existing retained-state project.

The separate payment-reference multi-service deployment has coupled provider,
schema, image and evidence inputs; use its own deployment and migration
contract rather than applying the standalone steps to that stack.

## Workloads

| Path | Release validated | Purpose |
|---|---|---|
| [`csv-postgres/`](csv-postgres/) | `oxide-batch` `0.6.0` | Streaming CSV → PostgreSQL restartable batch import: transaction/checkpoint/restart semantics, crash recovery, application-level idempotency, resource bounds. |
| [`postgres-postgres/`](postgres-postgres/) | `oxide-batch` `0.6.0` | PostgreSQL → PostgreSQL cursor + keyset/paging restartable transform (campaign #63): deterministic source identity, released enlisted batch writer, independent streaming verification, and rollback + real hard-crash/new-process recovery for both reader modes. Retained larger-dataset resource evidence is the final campaign slice. |
| [`postgres-local-partition/`](postgres-local-partition/) | `oxide-batch` `0.6.0` | Dense single-host local-partition scaling and recovery campaign (#93): deterministic range ownership, bounded worker/pool behavior, hard-crash/new-process restart, cancellation/drain, and retained scale evidence without upgrading the framework's transaction guarantees. |

## Accepted comparative benchmark evidence

**Correctness gates performance claims.** A candidate enters a primary
performance comparison only after its clean execution, transaction/checkpoint
boundary, hard-death recovery, and final-state equivalence satisfy the selected
semantic comparison class. A faster run with weaker durability is not accepted
as a comparable result.

Campaign [#79](https://github.com/luceat-lux-vestra/oxide-batch-workloads/issues/79)
produced the accepted four-way PostgreSQL → PostgreSQL same-runner observation.
The retained canonical run is
[workflow run 34045256715](https://github.com/luceat-lux-vestra/oxide-batch-workloads/actions/runs/34045256715),
at exact `main` SHA `e7b7e31bd12890ebb5a13f32acb22bb66019ccde`.

Canonical configuration and runtime provenance:

- runner: `ubuntu-24.04`;
- PostgreSQL: `18.6`;
- rows: `1,000,000`, seed `20260904`;
- chunk size: `1000`;
- cursor fetch size: `500`;
- paging page size: `750`;
- warmups: `2` per candidate/mode;
- measured rounds: `8` per candidate/mode;
- raw Rust: sqlx `0.9.0`;
- OxideBatch: exact published `0.6.0`;
- raw Java: pgjdbc `42.7.13`;
- Spring Batch: `6.0.5`;
- Java: Temurin/OpenJDK `25.0.4.1` LTS;
- Rust: `rustc` / `cargo` `1.98.1`.

The table below reports **paired median elapsed ratios (`B/A`)** from the
retained report. These are not ratios of aggregate medians and not a
single-run winner.

| Comparison | Cursor | Paging | Interpretation |
|---|---:|---:|---|
| raw Rust → OxideBatch | `1.2455×` | `1.4052×` | Rust-side framework/lifecycle attribution |
| raw Java → Spring Batch | `2.2815×` | `1.9718×` | JVM-side framework/lifecycle attribution |
| raw Rust → raw Java | `1.0343×` | `1.0373×` | Runtime/driver/system observation only |
| OxideBatch → Spring Batch | `1.8692×` | `1.4669×` | Product-level same-host observation; language/runtime effects remain |

Artifact and report integrity for that accepted run:

- artifact: `postgres-postgres-four-way-34045256715-1`;
- artifact ID: `9993337888`;
- artifact SHA-256: `57044dc37ae29794d3f81c5eb9641a4bc4d4d532f80e5cde85a8721673d35f4b`;
- report SHA-256: `9210f56606ea99e3d25d4f0fe8174247bdf9b8acad60ddbd75c1d09fc5dd30a2`.

These hosted-runner numbers are **observational evidence**, not a protected
numeric threshold and not an unqualified “X% faster/slower” marketing claim.
Retained limitations include hosted-runner variability, non-isolated Spring
bootstrap cost beyond the recorded launcher/bootstrap boundary, cross-language
startup/runtime effects, and the absence of symmetric transaction-count
instrumentation where that instrumentation would perturb the measurement.

### Semantic qualification can exclude a candidate before benchmarking

Campaign [#86](https://github.com/luceat-lux-vestra/oxide-batch-workloads/issues/86)
qualified JBeret `3.2.0.Final` on Java 25 / PostgreSQL 18 before allowing a
performance stage. Clean cursor and paging execution passed, but external
SIGKILL after the workload writer's business commit exposed a durable-boundary
mismatch in both modes: business rows had advanced to `300` while JBeret's
durable reader/write checkpoint remained at `200`. Public
`JobOperator.restart(...)` then replayed from customer `201` and failed on the
already-committed destination primary key.

Result: JBeret `3.2.0.Final` **fails `semantic-parity-minimal-durability` for
this workload and is reference-only**. No primary JBeret performance comparison
was run, and no numeric JBeret performance claim is made.

Each workload is a standalone Cargo project with its own `Cargo.lock`
pinned to a published `oxide-batch = "=X.Y.Z"` (registry source, verifiable
in the lockfile — never a path/git dependency), its own CI, and its own
evidence under `validation/`.

[`workloads.json`](workloads.json) is the canonical inventory used by repository
controls to determine which top-level Cargo projects are validation workloads.
A top-level Cargo project that is repository-owned tooling rather than a
validation workload must be listed explicitly as a reserved project with a
non-empty rationale; it must not be silently omitted from the inventory.

## CI: registry-driven aggregate gates

The merge-gate workflow (`.github/workflows/ci.yml`) never hardcodes a
workload's build/test/service commands. It fans out over every registered entry
and invokes a small, stable, workload-owned contract (`<workload>/ci/validate`)
— see [`.github/WORKLOAD_CONTRACT.md`](.github/WORKLOAD_CONTRACT.md) for the
full contract, including the structural separation between real `workloads`
and bounded CI `fixtures` and the per-entry MSRV policy resolved from each
`Cargo.toml`.

The stable workload aggregates are `workloads-ci` and
`workloads-msrv` (computed by `.github/scripts/aggregate_verdict.py`).
The stable `supply-chain` authority validates every real workload's locked
dependency graph sequentially from the canonical registry, and
`dependency-review` remains the separate diff-scoped dependency-change
authority. The live protected `main` ruleset requires the
single **`Merge Gate`** status context. This is not a reduction of semantic
coverage: `.github/workflows/ci.yml` implements `Merge Gate` as a fail-closed
aggregate that requires successful discovery, workload CI/MSRV shards, the
`workloads-ci` and `workloads-msrv` aggregates, the single-runner
`supply-chain` authority, and `dependency-review` for pull requests. The gate rejects missing, skipped,
or unsuccessful mandatory dependencies. The same canonical PR DAG conditionally
invokes the maintained JBeret clean, JBeret crash/restart, PR4 four-way semantic,
and repository-governance qualification workflows when the PR diff intersects
their existing scopes. Applicable qualification lanes must succeed; non-applicable
lanes must be skipped, and an unclassifiable diff fails closed by enabling every
qualification lane.

Failure investigation remains a fail-closed engineering discipline, but no
dedicated PR-body declaration, `failure-triage` status context, or sticky
failure-classification reporter is part of merge authority.

Per-workload shard job names are implementation details and are never branch
protection contracts.

## Adding a workload

A new workload gets its own top-level directory, its own `ci/validate`
contract entrypoint, and an entry under `workloads` (never `fixtures`) in
[`workloads.json`](workloads.json) declaring its MSRV policy (resolved from
its own `Cargo.toml`, never duplicated in the registry). It does not touch
another workload's dependency version, database schema, or CI
implementation.
Repository-level discovery must fail closed until the new project is
registered. See `csv-postgres/README.md` for what a workload's own
documentation should cover (quickstart, schema, restart semantics actually
observed, findings, resource notes, evidence reproduction).
