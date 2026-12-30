# Galaxy S10 / Termux endurance deployment

This directory prepares campaign #203's `postgres-postgres` endurance controller for the real
Galaxy S10 / Termux node. It does **not** authorize or perform a device smoke by itself.

## Runtime layout

Source checkout and runtime state stay separate:

```text
~/server/repos/oxide-batch-workloads/                  # source checkout
~/server/workloads/oxide-batch-workloads/postgres-postgres/
  releases/<repository-sha>/                           # immutable deployed release
  current -> releases/<repository-sha>
  .install.lock                                      # exclusive install/start handoff lock
  .publish-pending                                    # revision awaiting both pointers (when present)
~/server/config/oxide-batch-workloads/postgres-postgres-endurance/
  campaign.env                                         # operator-owned runtime configuration
~/server/data/oxide-batch-workloads/postgres-postgres-endurance/
  controller.pid                                       # lifecycle ownership marker only
~/server/evidence/oxide-batch-workloads/<campaign-id>/ # durable campaign evidence
~/server/logs/oxide-batch-workloads/postgres-postgres-endurance/
  current, @*, config                                  # raw svlogd output only
```

The runit service name is `oxide-batch-postgres-endurance`. `install.sh` creates it as a symlink
directly to the selected immutable `releases/<repository-sha>/service` directory, never through
`current/service`. This keeps runit supervision bound to one release while `current` is switched
during deployment. Every release contains a `service/down` file, so registration never
auto-starts the campaign. `device-control start` uses `sv once`: the controller is run once and
is not automatically restarted after either semantic success or failure.

The controller remains the only campaign/sequence authority. The service wrapper does not choose
or increment logical sequences.

## Exact validation subject

The installer requires the checked-out Git revision and clean workload sources.
It checks the exact published OxideBatch pin and `postgres` feature against
[`Cargo.toml`](../../Cargo.toml) and [`Cargo.lock`](../../Cargo.lock) using the
repository's provenance validator, then records that
declaration, the lockfile SHA-256, and the two supplied executable SHA-256s in
deployment record v2. This binds the installed bytes and the checked source
declaration in one record; it does **not** attest that those supplied binaries
were compiled from that source. Build the two binaries together from the
verified checkout using the locked build, and keep that build evidence for a
campaign. No path/git/unpublished framework substitution is allowed.

## Build and install

Python 3.11+ and Git must be available at installation time; the deployed service
does not need them. Build the exact selected repository revision for the device
with `cargo build --locked --release --bin postgres-postgres --bin
postgres-postgres-endurancectl` in the workload directory, then invoke:

```sh
sh ./deploy/s10/install.sh \
  --repo-sha "$(git rev-parse HEAD)" \
  --workload-bin target/release/postgres-postgres \
  --controller-bin target/release/postgres-postgres-endurancectl \
  --shell-bin "$PREFIX/bin/sh" \
  --server-root "$HOME/server" \
  --service-root "$PREFIX/var/service"
```

On Termux, invoke the installer through `sh` rather than relying on the source checkout's
`#!/usr/bin/env sh` shebang. The installer then rewrites every installed shell entry point
(`device-control`, `pre-iteration-guard`, and both runit `run` scripts) to the explicit
`--shell-bin` path. This avoids any runtime dependency on the nonexistent Android
`/usr/bin/env`. Outside Termux, `--shell-bin` may be omitted and defaults to the absolute
`sh` found on `PATH`.

The selected shell path is recorded in `deployment.json` as `shell_binary` for deployment
provenance.

Installation stages the complete release before publishing it and changes each
pointer with a same-filesystem rename. Never redeploy concurrently with manual
controller start or management. When a prior deployment exists, replacement
requires matching current/service pointers, a controller with the same
cutover-lock protocol, runit reporting the controller down, and no PID marker; nothing automatically stops a running
service or clears a marker. Refusal before publication leaves the previous
release and pointers in place. Identical reinstall after a completed
publication is a no-op, even while running, and does not reactivate an older
release. Changed files or a legacy record at the same revision are refused,
not rewritten; deploy a new revision instead.

The installer writes `.publish-pending` with the candidate revision before
moving the staged release into place, then removes the marker only after both
link updates succeed. A retry refuses to proceed while that marker exists.
After an interrupted publication, verify no installer is running and inspect
the marker, the candidate record, and both pointers before any manual recovery.
Do not simply delete the marker and retry an inactive candidate: an identical
historical release is not automatically activated. The two pointer changes
are not a single atomic operation. An abrupt process exit can also leave
`.install.lock`. Before clearing a stale lock, verify neither an installer nor
a campaign launch is still running and the runit controller remains down.
If you cannot verify this, leave the lock in place.

The service's campaign entry point takes the same exclusive lock as the
installer, rechecks both pointers, and records its controller PID before
releasing the lock. If publication wins the lock, an old campaign request is
refused; if startup wins, the PID prevents publication. A successful `sv once`
only acknowledges a request. Check controller status and campaign evidence
to confirm execution.

An already-installed controller that has no cutover-lock marker cannot
participate. For the one-time migration, stop it, verify its controller and
runit supervision have exited, prevent any other operator or scheduled launcher
from starting it, and unregister both old pointers before installing. Keep
the old release directory, configuration, data, and evidence. The installer
does not stop or unregister that deployment for you. Do not bypass the
campaign entry point by running a controller binary directly during cutover.

Installation does not migrate, reset, seed, start, or resume a campaign. It
preserves existing `campaign.env` and log-rotation configuration.

Before a later device-smoke checkpoint, edit:

```text
~/server/config/oxide-batch-workloads/postgres-postgres-endurance/campaign.env
```

The local-only PostgreSQL default intentionally retains the existing S10 policy:

- host `127.0.0.1`;
- Termux user `u0_a1510`;
- trust/no-password;
- database `postgres_postgres_workload`.

No credential-hardening change is part of campaign #203.

## Lifecycle

From the selected release:

```sh
current="$HOME/server/workloads/oxide-batch-workloads/postgres-postgres/current"
"$current/bin/device-control" validate
"$current/bin/device-control" status
```

The later smoke/campaign owner may use:

```sh
"$current/bin/device-control" start
"$current/bin/device-control" stop
"$current/bin/device-control" status
```

`start` delegates to `sv once`, not `sv up`, specifically to prevent a completed or failed bounded
controller invocation from becoming an automatic restart loop. Planned SIGKILLs target workload
children inside the controller; they do not change this supervisor contract.

`controller.pid` is only a process-ownership marker. A leftover marker causes `start` to fail closed.

`status` reports one of:

- `none` when no marker exists;
- `live:<pid>` when the marker PID accepts a signal probe;
- `stale:<pid>` when the PID is not observable;
- `indeterminate:<pid>` when the PID appears to exist but the observer cannot authoritatively
  signal it. Android ADB `run-as` may produce this state when SELinux denies `kill -0`.

Only a proven `stale` marker may be cleared:

```sh
"$current/bin/device-control" clear-stale
```

`clear-stale` refuses both `live` and `indeterminate` states, and `start` requires `none`.
There is no automatic stale-state deletion.

## Disk guard

The merged controller executes `bin/pre-iteration-guard` before every selected logical iteration.
The bridge invokes the existing device policy at:

```text
~/server/scripts/disk-guard.sh
```

The device policy remains 20% minimum free space and 20 GiB minimum absolute free space. The bridge
does not rewrite those thresholds.

Bridge behavior is fail-closed:

- underlying nonzero exit: propagated;
- output containing an `ALLOW` token with exit 0: allow;
- output containing a `BLOCK` token with exit 0: exit 75 / block;
- missing or unrecognized output: exit 70 / block.

Guard stdout/stderr is inherited by the endurance controller and therefore reaches the service raw
log. The controller's own structured `GuardAttempt` remains the durable semantic record.

The guard never deletes evidence, business rows, or `oxide_batch.*` metadata to recover disk space.

## Raw-log bounds

The service log uses Termux/runit `svlogd` with this checked-in configuration:

```text
s8388608
n16
```

That rotates a raw log at 8 MiB and retains at most 16 rotated files (roughly 128 MiB of rotated raw
logs plus the active file). This bound applies only to:

```text
~/server/logs/oxide-batch-workloads/postgres-postgres-endurance/
```

It does **not** target the durable evidence root. In particular, rotation never deletes or truncates:

- `campaign.json`
- `events.jsonl`
- `iterations/`
- `samples.jsonl`


Resource process observations are an additive extension of the existing
`oxide-batch-workloads.endurance-sample/v1` record. On Linux/Android, each
observable child process may retain:

- `VmRSS` plus `smaps_rollup` RSS/PSS/private/shared/swap byte counters;
- cumulative minor/major page faults and CPU ticks from `/proc/<pid>/stat`;
- voluntary/non-voluntary context switches and thread count from
  `/proc/<pid>/status`;
- open FD count from `/proc/<pid>/fd`.

The original v1 fields and meanings are unchanged, so existing #203 summaries
remain readable. `smaps_rollup` and FD observations are nullable where the
kernel, Android procfs policy, process lifetime, or permissions do not expose
them; the sample retains an explicit unavailability reason instead of
fabricating a value. These observations are resource evidence, not leak
classification or allocator-performance timing.
- `failures/`
- `summary.json`

Crash/failure diagnostics required by the evidence contract belong under durable `failures/`, not
only in raw stdout/stderr.

Existing `s10-health` five-minute snapshots remain separate and are correlated later by timestamps;
this deployment does not duplicate that service.

## Readiness boundary

Issue #232 is complete when these assets are merged and repository-side tests pass. The next bounded
checkpoint may install the merged revision on the S10 and perform path/permission/toolchain/service
readiness checks only. A clean device iteration, deterministic crash/recovery smoke, and the real
24-hour / 100-iteration campaign remain later checkpoints.
