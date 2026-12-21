# Workload Validation Roadmap

**State:** Active

This repository is the external-consumer evidence program for published OxideBatch releases. It validates real workloads against exact crates.io artifacts and uses the resulting evidence to drive framework work. It does not mirror every Spring Batch class or incubate unpublished OxideBatch changes.

## Program principles

1. **Published artifacts only.** Every workload consumes an exact published OxideBatch version from crates.io; no path/git/workspace patch may satisfy validation.
2. **Correctness before throughput.** Final-state correctness, transaction/checkpoint semantics, restart/recovery, resource bounds, and diagnostics gate benchmark claims.
3. **Workloads drive framework changes.** Framework-owned defects or missing contracts are reproduced here, reported upstream, fixed/released there, then revalidated here against the new published artifact.
4. **No consumer-side concealment.** Workarounds remain explicit and never turn a limitation into an unsupported framework claim.
5. **Real failure boundaries.** Restart claims use deterministic failure points and a genuine new process after hard termination where applicable.
6. **Independent verification.** Evidence must detect deliberate corruption of source/final state.
7. **Bounded resources.** Streaming/large-data claims require bounded memory, connections, file handles, tasks, queues, buffers, and metadata growth.
8. **Scheduler/platform agnostic core.** External ecosystems are validated through public OxideBatch contracts. Specific schedulers, control planes, dashboards, secret stores, brokers, or platform operators are not automatically framework features.

## Evidence baseline

Every significant campaign records, as applicable: workload SHA; exact OxideBatch version/registry provenance; lockfile; deterministic dataset identity; chunk/page/fetch size; failure point; toolchain/OS/container/database/broker versions; clean/recovered final-state digests; checkpoint/resume position; reprocessing/duplicates/skips/losses; runtime/CPU/RSS/I/O/connections/transactions; and external-system configuration that materially affects semantics.

Evidence must distinguish framework guarantees, application idempotency, and external-system guarantees.

## Governance axes and release evidence horizons

The program uses two independent GitHub ownership axes. They answer different questions and must not be collapsed into one hierarchy.

### Capability ownership: Epic -> Track -> Campaign

- #8 is the long-lived program Epic.
- Tracks #10-#22 own durable capability/evidence dimensions.
- A concrete campaign has exactly one primary parent Track and may cross-link other Tracks whose evidence it contributes to.
- Epic and Track issues remain milestone-null unless a later explicit governance decision changes this model.
- Track ownership is authoritative for *what capability surface* a campaign validates.

### Release ownership: native evidence-horizon milestones

A native GitHub milestone groups concrete campaigns that validate a bounded published OxideBatch release family or evidence horizon. Milestone assignment answers *which published release horizon owns the campaign's completion evidence*; it does not replace Track ownership.

Historical closed horizon:

- `OxideBatch 0.6 External Validation` (native milestone #1) is closed and owns the final completed 0.6.x campaign set: #51, #63, #73, #79, #86, #93, and #98.
- Fresh closure readback recorded `state=closed`, `open_issues=0`, `closed_issues=7`, with `closed_at=2026-09-15T23:50:39Z`.
- For the latest public framework version, see [OxideBatch Releases](https://github.com/luceat-lux-vestra/oxide-batch/releases/latest). The closed 0.6.x milestone remains historical and does not establish the current framework version or a successor horizon.
- For the exact version consumed by each workload, see the [`postgres-postgres`](postgres-postgres/Cargo.toml) (`=0.7.0`), [`csv-postgres`](csv-postgres/Cargo.toml) (`=0.6.0`), and [`postgres-local-partition`](postgres-local-partition/Cargo.toml) (`=0.6.0`) manifests and their committed lockfiles. A dependency pin identifies the release consumed, not campaign acceptance or a compatibility claim; active 0.7.x external validation is tracked under open native milestone #4 (`OxideBatch 0.7 External Validation`), where `#63`'s retained validation artifacts in [`postgres-postgres/README.md`](postgres-postgres/README.md) remain historical `0.6.0` evidence separate from accepted `0.7.0` evidence such as `#323`'s ARM64 allocator campaign in [`postgres-postgres/benchmark/PROFILE_HARNESS.md`](postgres-postgres/benchmark/PROFILE_HARNESS.md). Establish any subsequent release-family evidence horizon only when concrete external validation of that published release family begins.
- Long-lived Epic #8 and Tracks #10-#22 remain intentionally milestone-null.

### Campaign activation invariant

Before the first implementation PR for a campaign that counts toward a release evidence horizon:

1. the campaign is concrete and ready under the #8 decomposition rules;
2. its primary Track ownership and any material cross-links are explicit;
3. the applicable native evidence-horizon milestone exists and is open;
4. the campaign is assigned to exactly one applicable evidence-horizon milestone; and
5. the exact published OxideBatch dependency/version scope agrees with that milestone's release horizon.

A milestone's existence or a campaign's milestone assignment does **not** authorize speculative work by itself.

### Evidence-horizon closure invariant

Close a native evidence-horizon milestone only when:

1. every horizon-owned campaign is completed, or has been explicitly moved/reclassified with a recorded rationale;
2. retained evidence and release-facing claims agree with the final completed campaign set;
3. no speculative/future Track work was pulled into the milestone merely to make the horizon appear complete; and
4. the closed native milestone state is confirmed by a fresh GitHub readback.

### Release-family transition rule

- Create a new native evidence horizon only when concrete external validation of a new published release family begins.
- Do not migrate completed historical campaigns merely to populate a newer horizon.
- A campaign that deliberately validates an upgrade across release families must state which evidence horizon owns its completion evidence and cross-link the other release context where needed.

### Supplemental evidence against a closed release family

A closed release-family horizon is immutable, but its closure does not prohibit later business-shaped validation against the same exact published OxideBatch artifact.

A later campaign may run **milestone-null as supplemental evidence** when all of the following hold:

1. the campaign is explicitly classified as supplemental and is not counted as part of the already-closed release horizon;
2. its primary native Track ownership and material cross-links are established before implementation;
3. it still consumes an exact published OxideBatch version under the repository's published-artifact rules;
4. the campaign records the closed historical horizon it must not mutate or reopen;
5. retained evidence and claims state that the result is supplemental validation of the exact artifact, not retroactive completion evidence for the closed horizon; and
6. any later promotion to release-facing horizon evidence requires an explicit reclassification and assignment to an open applicable native milestone before that stronger claim is made.

This disposition exists for concrete post-horizon campaigns whose value comes from a new business/reference-system surface rather than from reopening an already-audited release checklist. It must not be used to bypass a required open horizon for a new published release family.

## Track A — Item I/O and resources

### P0
- [x] CSV/flat-file -> PostgreSQL (`csv-postgres`)
- [x] PostgreSQL -> PostgreSQL: cursor/streaming reader, keyset/paging reader, batch insert/update/upsert, same-resource transaction/checkpoint semantics, large-data resource bounds, hard-crash/new-process restart — completed for the published `0.6.0` horizon by campaign #63 / `postgres-postgres`.

### P1
- [ ] Multi-resource files -> PostgreSQL: deterministic resource ordering/identity, restart across resource boundaries, changed-source handling.
- [ ] JSON/JSONL <-> PostgreSQL: structured streaming, malformed records, restart-safe output where applicable.
- [ ] Kafka <-> PostgreSQL: offset/checkpoint/business-commit ordering, replay/idempotency, rebalance/backpressure where supported.
- [ ] Object storage/remote resource -> PostgreSQL: object identity/versioning, bounded streaming, changed-object restart behavior.

### P2 / evidence-driven
- [ ] fixed-width flat files
- [ ] XML streaming
- [ ] Avro or another schema-bearing binary format
- [ ] stored-procedure reader/writer
- [ ] AMQP/JMS/NATS/Pulsar/SQS/Redis Streams according to real demand and released support
- [ ] HTTP pagination/streaming source and webhook/effect sink
- [ ] custom reader/writer proving extension APIs without private framework access

Do not mechanically clone the Spring Batch adapter catalog; add workloads for materially different contracts.

## Track B — Processing, flow, and failure semantics

- [ ] transform/map, filtering, validation
- [ ] bounded retry/backoff, skip, rollback/no-rollback where supported
- [ ] deterministic ordering plus ordering-violation detection
- [ ] duplicate/missing-record detection
- [ ] partial writes and chunk-boundary failures
- [ ] pre-commit, post-business-commit, checkpoint, and ambiguous-commit boundaries where meaningful
- [ ] hard kill + new-process restart
- [ ] changed source/input identity and schema incompatibility during resume
- [ ] idempotent vs non-idempotent writers
- [ ] stop/abandon/recover/restart operator semantics
- [ ] multi-step/conditional-flow persisted-decision restart scenarios when released
- [ ] component lifecycle/leak checks

## Track C — Database and metadata portability

PostgreSQL remains the reference database. Portability campaigns must validate semantics, not just connectivity.

- [ ] PostgreSQL across supported majors
- [ ] Oracle enterprise portability
- [ ] MySQL/MariaDB when a released adapter exists
- [ ] SQL Server when a released adapter exists
- [ ] SQLite/other repository modes only when claimed

Each campaign should cover bind/type behavior, decimals/timestamps/time zones, Unicode/large values, cursor/fetch/paging/keyset behavior, generated keys, batch updates/upserts, isolation/locking/deadlocks, optimistic conflicts/concurrent launch, metadata schema/migrations, realistic history query/index behavior, backup/restore, retention/archive/purge, same-resource enlistment, cross-resource delivery semantics, TLS and least-privilege roles.

## Track D — Benchmark program

Benchmarking starts only after comparable correctness/recovery passes. The detailed candidate lifecycle and current comparison classification are owned by Track D issue #13; this roadmap records the durable high-level roles.

**Completed `0.6.0` evidence slice:** #51 established the fresh OxideBatch
baseline, #73 added the raw Rust/sqlx attribution control, #79 produced the
accepted raw-Rust/OxideBatch/raw-Java/Spring Batch comparison, and #86
qualified JBeret as reference-only after it failed the selected durability
comparison class. The matrix below remains a broader expansion backlog; those
completed campaigns do not imply that every dataset/chunk/cold-warm point has
been exercised.

Comparison roles:
1. raw Rust + direct driver — Rust runtime/driver attribution baseline;
2. OxideBatch — framework subject under equivalent durability/verification semantics;
3. raw Java + direct JDBC — JVM/driver attribution baseline where a JVM framework is compared;
4. Spring Batch 6 — primary direct semantic/product baseline;
5. JBeret / Jakarta Batch — secondary direct batch-framework reference, promoted only after workload-specific semantic qualification.

Conditional Rust ecosystem watch/reference:
- `spring-batch-rs` is actively developed but is **not a current direct competitor** for enterprise restart/repository semantics.
- Promote it only when a concrete workload proves comparable durability, checkpoint, repository, and crash/restart behavior without weakening the accepted comparison class.

Execution/performance references such as DataFusion, Flink, Spark, and Beam are not feature-parity competitors. Use them only for explicitly comparable execution or scaling slices as classified by #13.

Controlled variables: identical logical input/final state, same DB/schema/indexes/durability, same chunk/page/fetch sizes where possible, same host/container limits and DB placement, release builds/production-equivalent JVM settings, recorded runtime/driver/framework versions, startup/warm-up separated from steady state, verification cost equalized or reported separately.

Initial matrix:
- [ ] 100k / 1M / 10M records; larger manual runs where CI cost is excessive
- [ ] chunk sizes 100 / 500 / 1k / 5k
- [ ] cold and warm/repeated runs where meaningful
- [ ] multiple measured runs; report median/distribution
- [ ] clean processing and deterministic ~50% crash/recovery

Metrics: wall-clock/throughput, CPU, peak/steady RSS, connections and transaction/commit counts, commit/ack latency, startup, I/O, recovery duration, reprocessed/duplicated/skipped/lost items, final-state digest equivalence.

Raw-driver results are required before interpreting Rust-vs-Java results.

## Track E — Scalability and concurrency

**Completed `0.6.0` evidence slice:** campaign #93 added the
`postgres-local-partition` workload and completed the bounded dense
single-host local-partition scaling/restart/cancellation baseline for the exact
published `0.6.0` API. The checklist below remains the broader long-lived
scalability program and is not closed by that one campaign.

Only after single-worker semantics and baseline performance are trustworthy:
- [ ] bounded-memory scaling with dataset size
- [ ] repeated-job connection/file/task/metadata retention
- [ ] parallel independent steps/workloads
- [ ] local multi-threaded/chunk processing where released
- [ ] deterministic partition/range ownership and restart
- [ ] bounded prefetch/backpressure/queue depth/slow-sink behavior
- [ ] cancellation/graceful drain/crash-restart under load
- [ ] remote chunking/partitioning/step execution only when published capabilities exist

Distributed campaigns must additionally validate duplicate/delayed messages, leases/fencing, stale workers, coordinator/worker restart, network partitions, artifact/version mismatch, reassignment, bounded credits/queues, and rolling protocol compatibility.

## Track F — Scheduler and orchestrator interoperability

OxideBatch remains scheduler-agnostic. Validate external scheduling through public CLI/operator/API boundaries.

**Completed `0.6.0` evidence slice:** campaign #98 qualified the
scheduler-neutral external **process launch/lifecycle** boundary using the
existing PostgreSQL workload. It intentionally did not implement cron,
systemd, Kubernetes CronJob, Quartz, Airflow, Temporal, or another scheduler
product, so the product-specific integration shapes and broader contract
checklist below remain future work.

Integration shapes:
- [ ] process-oriented scheduler: cron/systemd timer/Kubernetes CronJob/enterprise scheduler
- [ ] in-process scheduler library via public Rust APIs
- [ ] workflow/orchestrator via process/service boundary

Contract:
- [ ] deterministic job identity and typed parameter mapping
- [ ] external run identity correlated with JobInstance/JobExecution
- [ ] duplicate launch and overlapping-trigger behavior
- [ ] restart vs new-instance semantics
- [ ] machine-readable status/exit categories
- [ ] async launch + bounded polling/inspection
- [ ] stop/cancel and scheduler-visible outcome
- [ ] retry after timeout/lost response without duplicate business effects
- [ ] misfire/backfill handled externally
- [ ] scheduler owns timezone/DST; OxideBatch receives explicit parameters
- [ ] independent scheduler/launcher/batch-process crashes
- [ ] multiple scheduler nodes cannot bypass durable launch/idempotency guards

Do not open a framework issue merely to “add Quartz”; open one only for a missing scheduler-neutral contract.

## Track G — Event-driven launch and completion feedback

Launch sources:
- [ ] file/object arrival
- [ ] SFTP/FTP ingestion boundary
- [ ] Kafka/broker message
- [ ] webhook/HTTP request
- [ ] database/outbox event when realistic

Contract:
- [ ] event identity -> typed JobParameters mapping
- [ ] duplicate/redelivered event -> idempotent launch
- [ ] acknowledgement at a documented safe point
- [ ] launch failure/timeout does not lose the trigger
- [ ] bounded intake/backpressure under bursts
- [ ] validation/security for untrusted trigger metadata
- [ ] explicit ownership of archive/quarantine behavior

Completion/failure feedback:
- [ ] stable completion/failure projection
- [ ] correlation to initiating trigger and OxideBatch execution
- [ ] duplicate notification tolerance
- [ ] notification failure cannot rewrite durable job outcome
- [ ] adapters remain external unless a released generic framework event port is under test

## Track H — Control-plane and automation interoperability

Validate a thin external REST/gRPC wrapper using only public operator/explorer APIs.

- [ ] launch/inspect/list/stop/restart/abandon/recover
- [ ] bounded pagination for large history
- [ ] idempotency keys and optimistic conflicts
- [ ] machine-readable errors without SQL/credentials/raw parameters/payloads
- [ ] deployment-owned auth/RBAC with sufficient external enforcement context
- [ ] concurrent operator requests and lost-response retries

The wrapper is API-usability evidence, not an embedded control-plane commitment.

## Track I — Observability and operational tooling

- [ ] OpenTelemetry-compatible traces/metrics/events where public support exists
- [ ] Prometheus/OTLP reference collection
- [ ] job/step/chunk duration and throughput
- [ ] read/process/write/filter/skip/retry counts
- [ ] active executions, restart/recovery counters, terminal outcomes
- [ ] correlation across scheduler/event/control-plane boundaries
- [ ] bounded cardinality and exporter queues
- [ ] exporter outage cannot corrupt or indefinitely block batch work
- [ ] redaction tests for credentials, raw payloads, SQL values, sensitive parameters
- [ ] diagnostic/root-cause provenance sufficient to explain failed/recovered runs

## Track J — Deployment and process lifecycle

- [ ] standalone/systemd-style process
- [ ] Docker/container
- [ ] Kubernetes Job/CronJob
- [ ] ECS/Nomad/other runtime only for a distinct contract

Scenarios:
- [ ] SIGTERM graceful shutdown and bounded drain
- [ ] forced SIGKILL after deadline + recovery
- [ ] stable process exit codes
- [ ] immutable artifact/version identity
- [ ] config/environment injection and validation
- [ ] external task/container ID correlation
- [ ] restart on another host/container from durable state only
- [ ] resource limits/cgroup pressure/OOM where practical
- [ ] rolling deployment/version mismatch refusal where required

## Track K — Configuration, secrets, and security integration

- [ ] typed config precedence/validation
- [ ] secret injection without secrets in CLI args/evidence/logs/diagnostics
- [ ] Vault/Kubernetes Secret/cloud secret-store only as thin deployment examples
- [ ] credential rotation/reconnect where meaningful
- [ ] TLS/certificate failure diagnostics
- [ ] least-privilege DB/broker roles
- [ ] untrusted path/URL/resource validation
- [ ] no raw PII/business payloads in logs/traces/metrics/evidence
- [ ] reproducible dependency/supply-chain provenance

Auth/RBAC/secret storage remain deployment concerns unless a generic hook is proven missing.

## Track L — Upgrade, migration, retention, and disaster recovery

- [ ] workload dependency upgrade from one published OxideBatch release to the next without silent identity drift
- [ ] metadata schema forward migration and unsupported-newer-version refusal
- [ ] rollback/restore where claimed
- [ ] definition/config fingerprint change across restart
- [ ] large execution-history query behavior
- [ ] archive/purge/retention without breaking restartable executions
- [ ] DB backup/restore followed by inspect/restart/reconciliation
- [ ] corrupt/partial durable state rejection and diagnostics
- [ ] N/N-1 compatibility when published

Spring-to-OxideBatch migration/differential workloads belong here only when the framework reaches that compatibility milestone.

## Track M — Developer-facing extension and test-kit usability

- [ ] custom reader/processor/writer/listener/policy using only public APIs
- [ ] deterministic clean/failure/restart/corruption fixtures
- [ ] published test-kit failure injection ergonomics
- [ ] API/compile-time friction recorded as framework ergonomics findings rather than hidden helpers
- [ ] extension compatibility across releases when the SDK contract stabilizes

## Coverage model

No single workload proves the entire framework.

| Workload/campaign | I/O | Restart/Tx | Integration | Ops | Perf | Portability |
|---|---|---|---|---|---|---|
| `csv-postgres` | CSV -> PostgreSQL | strong | minimal | resource/diagnostic baseline | baseline | PostgreSQL |
| `postgres-postgres` | DB -> DB | primary | operator-ready | metadata/resource | primary benchmark | PostgreSQL first |
| multi-resource | files -> DB | file-boundary | file/object arrival | identity/quarantine | secondary | PostgreSQL |
| Kafka/DB | broker <-> DB | cross-resource | event/messaging | backpressure | secondary | broker/version-specific |
| scheduler/control-plane | launch/control | duplicate/restart | scheduler/API | primary | not primary | repository-specific |
| Oracle campaign | DB -> DB | primary | deployment | operational | comparative | Oracle |
| distributed campaign | remote work | fencing/recovery | transport | primary | scale-out | topology-specific |

## Near-term sequence

Completed in the closed 0.6 evidence horizon:
1. Keep `csv-postgres` as the v0.6.0 external correctness/recovery reference (#51).
2. Build and qualify `postgres-postgres` correctness/recovery against exact published 0.6.0 (#63).
3. Establish the raw Rust/sqlx attribution baseline (#73).
4. Add the comparable Spring Batch reference and retained methodology/distributions (#79).
5. Qualify JBeret against the same PostgreSQL workload under the accepted durability/restart comparison class (#86).
6. Establish the dense single-host local-partition scaling baseline (#93).
7. Qualify scheduler-neutral external process launch/lifecycle behavior (#98). Preserve its explicit 0.6.0 gaps rather than treating campaign completion as full Track F coverage; recovery child-step closure remains tracked by `oxide-batch#269`.

Future work remains evidence-driven and requires a concrete campaign plus an applicable open release horizon:
8. Validate a thin control-plane wrapper only when the published public surface supports a meaningful bounded campaign.
9. Add event-driven file/object/message launch plus completion feedback.
10. Add real observability exporter integration and container lifecycle scenarios.
11. Add multi-resource/structured input coverage.
12. Add Kafka item I/O/cross-resource delivery only after DB transaction/restart semantics are stable.
13. Add Oracle portability before broad enterprise-database claims.
14. Exercise upgrade/migration/retention/DR across the next published release transition.
15. Add distributed execution only after released protocol/fencing/resource contracts exist.

Keep `spring-batch-rs` as a conditional ecosystem watch/reference until workload-specific enterprise restart/repository comparability is proven.

## Spring Batch as comparison baseline

Spring Batch is used for capability discovery and differential scenarios, not as an architecture to copy. Periodically re-audit item readers/writers/item streams; JobRepository/JobOperator/JobExplorer/parameters/restart metadata; retry/skip/flow/testing; local/remote scaling; message-based job launch and feedback; observability; enterprise scheduler integration; metadata migration and operational history.

Update this roadmap when Spring Batch changes materially affect an OxideBatch compatibility goal or reveal a useful external workload contract.

## Framework issue ownership

Open an issue in `luceat-lux-vestra/oxide-batch` only when external evidence shows framework ownership: incorrect semantics/data loss; missing scheduler/event/control-plane-neutral contracts; public API ergonomics forcing internal access; insufficient diagnostics; a missing capability already claimed by the release; demonstrated resource/performance overhead versus a fair raw baseline; or portability/transaction/restart defects belonging to core/adapter abstractions.

Do not open framework issues merely to add a specific scheduler, dashboard, secret manager, orchestration product, or deployment platform.

## Release feedback loop

1. Reproduce externally here.
2. Classify workload bug vs framework bug/missing capability/API ergonomics/docs/diagnostics/compatibility/performance.
3. Open/link a narrow upstream issue when framework-owned.
4. Fix and publish under the framework repository's own gates.
5. Deliberately advance the affected workload to the exact new published dependency.
6. Rerun correctness, crash/restart, resource, interoperability, portability, and relevant benchmark evidence.
7. Update claims only after the released artifact passes.

## When to return to framework-led development

Do not start a broad OxideBatch feature cycle merely because backlog exists. Resume broad framework work when workload evidence identifies a high-impact correctness gap or when repeated independent workloads expose the same missing abstraction, interoperability contract, or operational limitation.
