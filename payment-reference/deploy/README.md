# Third-party deployment selections

This directory records the external component inputs selected or qualified for
payment reference v1 and contains the bounded Merchant -> Gateway -> Kill Bill
-> payment-sandbox runtime used by the canonical online-payment qualification.

`third-party.lock.json` records reviewed selections and provenance; executable
build declarations remain maintained by their native dependency updaters.

## Active v1 selections

- Kill Bill 0.24.22.
- payment-sandbox v1.5.4.
- PostgreSQL: the exact coupled release recorded in `third-party.lock.json` and
  declared by the native Compose and Kill Bill DB Dockerfile inputs.

## PostgreSQL major upgrades and retained state

All three database images must advance together. The local policy checks that
Gateway and Merchant Compose images, the Kill Bill DB Dockerfile, publication
source, and reference evidence agree. The published OCI manifest retains the
actual source tag and digest; historical manifest records are not rewritten.
The earlier PostgreSQL 18.6 host qualification remains historical; the new
configuration requires its own runtime validation.

Do not attach a new major server to an old data directory or delete existing
named volumes. Preserve all three old DB volumes, the payment-sandbox state
volume and the original image/configuration set. Stop payment writers and
take independently verified consistent backups before migrating retained
state. PostgreSQL upgrades require a supported major migration or restore
into separate new clusters, plus validation of all provider/business state.
A fresh qualification uses an unused Compose project name and new volumes,
with the old stack stopped or isolated from its loopback ports. A clean
smoke is not evidence of retained-state migration or host qualification.
See [PostgreSQL upgrade documentation](https://www.postgresql.org/docs/current/upgrading.html).

## Qualified but deferred inputs

- Hyperswitch v1.129.0 standalone router.
- Redis 7.4.12 for a future Hyperswitch interoperability lane.
- Card Vault v0.9.0.
- `juspay/hyperswitch-killbill-plugin` source was qualified and rejected for
  unchanged v1 use.
- `deepanshu-iiitu/killbill-prism-plugin` was reviewed as an interoperability
  candidate and is not selected for v1.

Floating `latest`, floating Git branches and unverified payment-sandbox
downloads are forbidden.

## Runtime topology

`compose.yaml` is intentionally bounded to:

```text
Reference Merchant
  |
  +-- JDBC --> merchant-db / PostgreSQL (current reference release)
  |
  v
Gateway
  |
  +-- JDBC --> gateway-db / PostgreSQL (current reference release)
  |
  v
Kill Bill 0.24.22
  |
  +-- JDBC --> killbill-db / PostgreSQL (current reference release)
  |              + Kill Bill 0.24.22 DDL
  |              + payment-sandbox plugin DDL
  |
  v
repository-owned PaymentPluginApi
  |
  v
test-only one-shot fault proxy
  |
  v
payment-sandbox v1.5.4
```

Merchant, Gateway and Kill Bill are published only on host loopback for the
development and CI harness. Merchant/Gateway/Kill Bill communicate over the
internal Compose network.

For business-workload verification, two additional loopback-only
diagnostic/read paths are exposed without changing the online-payment topology.
Reconciliation uses the Merchant read path and provider truth read; recovery
also uses the direct provider truth surface:

- `MERCHANT_DB_PORT` (default `15435`) -> `merchant-db:5432`, used to freeze
  the Merchant-owned internal representation under a read-only transaction;
- `PAYMENT_SANDBOX_DIRECT_PORT` (default `18084`) ->
  `payment-sandbox:8080`, used only for the provider's supported
  `GET /payments/{provider_payment_id}` truth read.

The canonical Gateway/Kill Bill path still reaches payment-sandbox through the
fault proxy. The direct provider port is not a mutation path for campaign
evidence and must not be substituted for the canonical online-payment path.
Both diagnostic paths bind to `127.0.0.1` only.

The fault proxy is transparent unless explicitly armed by the smoke test and
its control listener is also loopback-only. Kill Bill and Gateway databases
remain internal-only.

Kill Bill follows published stable image releases through native Docker
Dependabot (prefer an official LTS channel if available). Maven discovery is
also enabled without provider ignores. Update candidates must align the image
release, upstream source commit, DDL manifest and Maven parent/API graph before
merge. A source release without a published compatible image is not a reason to
disable discovery. The maintained Dockerfile uses a release tag, not a digest
pin; the observed image-index digest in the lock is release evidence, not an
input selector. Campaign evidence retains actual runtime image identities.
The DB image assembles the matching source DDL and verifies every downloaded
blob hash. The lifecycle gate checks local alignment; independently review
upstream tag/parent/DDL and platform availability, and run the existing full
runtime smoke on each accepted update.

The repository-owned plugin is built with `mvn verify` and installed into the
Kill Bill bundle tree through KPM during the derived image build. The same
latest-LTS Maven builder JDK is copied into the provider image, preserving its
release and entrypoint. The wrapper probes the provider's legacy
`ScavengeBeforeFullGC` option against the selected JVM and removes only that
standalone option if explicitly rejected. All other JVM flags remain intact;
unknown startup failures are not ignored. Compatibility must pass the real
runtime and recovery gates. The runtime smoke and publication entrypoints resolve the LTS when
not supplied by CI. For direct Compose builds, run
`source .github/scripts/java-lts.sh; select_java_lts` at the repository root
before invoking Compose. Existing OCI no-build deployments do not resolve a JDK. Gateway is
built from the repository Rust workspace and receives Kill Bill tenant
credentials only through environment variables.

## Runtime smoke

Run the bounded qualification with:

```bash
bash payment-reference/deploy/smoke.sh
```

On success the local default result is written to
`payment-reference/deploy/evidence/payment-reference-scenario-result.json`.
Set `PAYMENT_REFERENCE_RESULT_PATH` to redirect it. Generated local JSON is
ignored by Git; CI writes the same contract into the runner temp directory and
uploads it as the `payment-reference-scenario-result` artifact for seven days.

The smoke owns local tenant bootstrap; the per-payment Gateway path never
silently creates or rotates a tenant.

The merged baseline proves the canonical Gateway -> Kill Bill ->
repository-owned plugin -> payment-sandbox lifecycle for AUTHORIZE, partial/final
CAPTURE, partial/final REFUND, AUTH_CAPTURE/PURCHASE, CANCEL/VOID and
side-effect-free GET.

The merged v1 runtime also places the Reference Merchant service and its
PostgreSQL truth in the Compose path. Its bounded integrated negative scenario
prepares Merchant state, calls Merchant AUTHORIZE, and traverses Merchant ->
Gateway -> Kill Bill -> plugin -> fault proxy.

It also proves negative idempotency behavior by checking that exact replay,
conflicting idempotency-key reuse and operation-id conflict do not increase the
Kill Bill transaction count.

For ambiguity, the test-only fault proxy forwards one armed provider mutation
to payment-sandbox, fully consumes the upstream response, then drops only that
downstream response. This deterministically models provider commit followed by
response loss.

For the bounded 503-before-side-effect scenario, the same proxy can instead
consume a one-shot synthetic HTTP response **before opening any upstream
connection**. The smoke arms HTTP 503 on the provider's initial
`POST /payments`, requires the Merchant result to remain
`PAYMENT_PENDING / RETRY_PENDING`, requires the proxy upstream-forward count
for that provider create to remain zero, and requires direct provider lookup to
return 404. Exact Merchant replay must retain the same Kill Bill identity and
still create no provider payment.

## Machine-readable scenario evidence

`../scenarios/v1/scenario-result.schema.json` defines the retained result
contract. The smoke emits one v1 JSON document containing five bounded cases:

- authorize -> capture -> refund lifecycle;
- auth-capture / purchase;
- authorize -> cancel / void;
- provider commit followed by response loss;
- provider 503 before side effect through Reference Merchant -> Gateway.

Every case retains deterministic scenario identity, Merchant operation/payment
IDs, Kill Bill payment/transaction IDs, provider payment identity, final
canonical state, final provider state, replay observations, and an
`unexpected_invariant_violations` array. Successful qualification requires
every unexpected-invariant array to be empty and requires all executed replay
checks to preserve the same Kill Bill identity without a duplicate provider
mutation.

The result also records `source_revision` from the executing environment
(`GITHUB_SHA` in GitHub Actions, otherwise `local`). It is evidence for the
exact executed runtime, not a replacement for the smoke assertions themselves.

The broader deterministic failure/async-outcome matrix merged via PR #264 and is
exercised by `fault-matrix-smoke.sh`; `smoke.sh` invokes that matrix and folds
its compact result into the retained runtime evidence.

Hyperswitch remains intentionally deferred. Reintroducing it later requires a
specific interoperability claim and executable proof that the additional
stateful layer adds validation value.

## payment-sandbox image

The stable upstream release, exact source commit and both architecture asset hashes
are maintained together through a reviewed update PR, not a permanent version freeze.
`third-party.lock.json` records release evidence; the Dockerfile is the executable
build input. The repository lifecycle gate checks their agreement and rejects
Compose release overrides. The OCI publication uses the same Dockerfile and context.
For a release migration, independently verify the official release/tag/asset hashes,
update the coupled inputs and requalify the payment-reference runtime and control helper.
Ordinary base-image changes remain native Dependabot updates.

`payment-sandbox/Dockerfile` builds a small runtime image from the exact
v1.5.4 published Linux binary. Both amd64 and arm64 asset hashes are embedded
and checked before installation.

This deliberately avoids building an evolving upstream `main` checkout.

## Evidence rule

Before any official campaign, resolve every container tag used by that campaign
to the exact runtime image digest on the target registry/architecture and retain
those digests in campaign provenance. A release tag is sufficient for
development bootstrap but not for final evidence.
