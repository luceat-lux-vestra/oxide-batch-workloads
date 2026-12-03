# payment-reconciliation-postgres

Issue owner: #148.

This top-level Cargo project is the first real OxideBatch business workload built
against the payment-reference system. The current executable compatibility target
is the exact published OxideBatch 0.7.0 artifact.

The committed `validation/*` artifacts remain historical supplemental evidence
for exact published OxideBatch 0.6.0. This qualification does not relabel or
rewrite that retained evidence; a future 0.7.0 evidence production run must create
a new canonical evidence set explicitly.

## Validation subject

Before changing the PostgreSQL image major or starting an existing Compose
project, follow the [retained-state upgrade guidance](../README.md#postgresql-compose-upgrades-and-retained-state).
The current runnable image is declared in `docker-compose.yml`; historical
qualification results retain their original database version.

```text
oxide-batch = { version = "=0.7.0", features = ["postgres"] }
rust-version = "1.95"
```

The committed lockfile is derived from the repository's already validated
`postgres-local-partition` dependency graph. Checkpoint 3 changes only feature
activation on already-resolved dependencies; it does not introduce a new direct
package.

## Checkpoint 3 boundary

Implemented:

- workload migration execution;
- real Merchant PostgreSQL snapshot acquisition under a repeatable-read,
  read-only transaction;
- v1 scope filtering by Reference Merchant `merchant_id` and Merchant
  `created_at` projected to a UTC business date;
- stable v1 Merchant states only: `AUTHORIZED`, `PAID`, `REFUNDED`;
- internal financial totals derived only from `SUCCEEDED` Merchant operations;
- provider acquisition only through payment-sandbox's supported
  `GET /payments/{provider_payment_id}` response;
- fail-closed base acquisition: the independently derived oracle must report
  `CLEAR` before a base snapshot is persisted;
- canonical source-row digests;
- deterministic derived scenarios:
  - `missing-provider`
  - `missing-internal`
  - `duplicate-provider`
  - `amount-mismatch`
- source-only independent oracle covering all seven frozen classifications;
- stored-digest recomputation and scenario expectation checking in `verify`.

Still intentionally unimplemented:

- OxideBatch reconciliation processing;
- CLEAR/HELD finalization/publication;
- crash/recovery;
- reset behavior;
- retained Evidence Contract v2 artifacts.

## Source boundary

The batch workload never reads Kill Bill internals or payment-sandbox storage.

```text
Reference Merchant PostgreSQL
        |
        | repeatable-read source projection
        v
internal_payment_snapshot

external_payment_mapping.provider_payment_id
        |
        | supported HTTP GET
        v
payment-sandbox /payments/{id}
        |
        v
provider_payment_snapshot
```

The two representations are frozen before any later OxideBatch job begins.
Recovery must reuse the recorded snapshot digests rather than silently refresh
external state.

Provider HTTP acquisition currently shells out directly to `curl` without a
shell, with a bounded connect/overall timeout. The intended source is the
loopback-only direct payment-sandbox port (`PAYMENT_SANDBOX_DIRECT_PORT`, default
`18084`), never the fault-proxy endpoint. This matches the existing
payment-reference runtime dependency and avoids introducing a second HTTP client
dependency into the validation subject.

## Commands implemented in checkpoint 3

```text
payment-reconciliation-postgres migrate --database-url <url>

payment-reconciliation-postgres snapshot \
  --database-url <workload-db> \
  --merchant-database-url <merchant-db> \
  --provider-base-url <payment-sandbox-or-fault-proxy-base> \
  --snapshot-id <id> \
  --business-date YYYY-MM-DD \
  --provider-scope <merchant-id>

payment-reconciliation-postgres derive-scenario \
  --database-url <workload-db> \
  --base-snapshot-id <clear-id> \
  --snapshot-id <derived-id> \
  --scenario missing-provider|missing-internal|duplicate-provider|amount-mismatch \
  [--delta-minor 1]

payment-reconciliation-postgres verify \
  --database-url <workload-db> \
  --snapshot-id <id>
```

`verify` is deliberately source-only at this checkpoint. It independently
recomputes snapshot digests and the expected `CLEAR | HELD` verdict; it does
not yet validate production reconciliation/finalization rows.

The migration owns only the `payment_reconciliation` schema. It does not
modify payment-reference source schemas or OxideBatch framework metadata.


## Checkpoint 4 — OxideBatch processing and publication boundary

Implemented in checkpoint 4:

- released `postgres_paging_reader` over the frozen snapshot tables, ordered by
  `provider_payment_id`;
- SQL aggregation only for per-side row counts and representative fields;
  business classification remains processor-owned;
- identifying OxideBatch job parameters:
  `snapshot_id`, `contract_version`, `business_date`, `provider_scope`,
  `scenario_case`, both snapshot digests, and `policy_version`;
- deterministic run identity derived from exactly those identifying values;
- processor-owned seven-way classification;
- released `postgres_batch_writer` under
  `ChunkDeliveryMode::AtomicSameResource`;
- idempotent detail upsert keyed by `(run_id, provider_payment_id)`;
- separate finalization transaction that independently derives mismatch count,
  aggregate financial delta, `CLEAR | HELD`, and a canonical result digest;
- publication invariant:
  - `CLEAR -> exactly one published_reconciliation row`;
  - `HELD -> zero published_reconciliation rows`;
- finalization replay checks the already-stored verdict/digest and remains
  idempotent.

The OxideBatch job never publishes directly. A completed framework execution
moves the workload-owned run to `PROCESSED`; only `finalize` may make a
publication authoritative.

### Processing commands

```text
payment-reconciliation-postgres run \
  --database-url <workload-db> \
  --snapshot-id <frozen-snapshot> \
  [--chunk-size 100] \
  [--page-size 250]

payment-reconciliation-postgres finalize \
  --database-url <workload-db> \
  --snapshot-id <frozen-snapshot>
```

Crash/recovery injection and replay evidence remain checkpoint 5 work.


## Checkpoint 5 — hard-crash recovery and replay matrix

The workload now exposes deterministic crash synchronization on the shipped
binary rather than using sleep-based timing or self-abort:

```text
run ... --fail-at-chunk N \
  --failure-mode during-write|after-business-commit \
  --pause-for-kill <marker>

run ... --pause-after-processing-commit <marker>

finalize ... \
  --finalize-crash-point before-commit|after-commit \
  --pause-for-kill <marker>
```

An armed failpoint writes its PID and semantic boundary to the marker and then
blocks. The integration harness waits for that exact marker and delivers a real
external `SIGKILL` to the child process.

`recover --snapshot-id <id>` resolves the exact immutable snapshot identity,
finds the matching OxideBatch `JobInstance`, and uses the public
`RecoveryRequest::mark_failed` / repository recovery API. It never mutates
`oxide_batch` tables directly. Only after framework recovery commits does the
workload-owned run transition from `PROCESSING` back to `PENDING`; a new
process then invokes `run` and resumes from the durable checkpoint.

The checkpoint-5 integration matrix proves:

- kill after detail INSERT but before chunk commit -> that chunk rolls back;
- kill immediately after atomic chunk commit -> detail + checkpoint remain
  durable together; a plain restart is rejected until explicit recovery, and
  continuation cannot hide duplicate delivery because the writer is insert-only;
- real process death immediately after the durable `PROCESSED` transition
  still publishes nothing until a new process finalizes;
- kill before finalization commit -> no verdict/publication is durable;
- kill after finalization/publication commit but before caller acknowledgement
  -> replay returns the already-committed result with one publication row;
- repeated CLEAR finalization remains exactly one publication;
- repeated HELD finalization remains zero publications.

Retained campaign evidence is intentionally still checkpoint 6 work.
