# AGENTS.md

## Shared policy reference

The stable common-policy identifier is EG-AI-001, including the shared
execution, recovery, CI and applicable operational contracts. For
owner-authorized agent work governed by that policy, the approved private
maintainer runtime resolves the current shared authority through its approved
mapping, verifies and loads the applicable policy before consequential work,
and pins the exact verified snapshot and provenance for that work unit. An
interrupted work unit may resume from its verified pinned snapshot; a new
authorized work unit resolves and verifies the current authority afresh. If
required loading or provenance cannot be verified, stop governed work rather
than infer policy. This stable reference is not a copy of the common policy;
no private locator or per-revision pin is published in this repository.

Public contributors prepare contributions under [README.md](README.md) and the
local target contracts below; review-only tools assess those same contracts.
Neither receives private-policy access or authority over maintainer
checkpoints, managed branch mutations, final merge or publication decisions.
This reference does not add a private-policy dependency to workloads, released
artifacts, public-registry validation or GitHub Actions. This repository
defines no separate repository-local Layer 2 operational contract.

## Repository-local authorities

- [Workload validation policy](docs/engineering/workloads-agent-policy.md)
- [Native repository governance](GOVERNANCE.md)
- [Dependency lifecycle](.github/dependency-update-policy.json), [workload contract](.github/WORKLOAD_CONTRACT.md), and [evidence contract](.github/EVIDENCE_CONTRACT.md).

This is an independent consumer validation suite for **published OxideBatch releases**, not the framework source tree. Every real workload must depend on an exact published OxideBatch version and commit its Cargo-generated lockfile resolving the public registry. No path/git/workspace override, patch, modified vendoring or unpublished framework artifact may satisfy validation. Never hand-edit lockfiles or patch framework source here to obtain a pass. The workload policy owns the precise provenance, verification and evidence obligations.

EG-AI-001 and shared recovery own the common execution lifecycle; the local domain and native governance policies own their specific contracts, not competing authorization procedures. Resolve actual conflicts before consequential work. Independent owners reconcile their own refs and evidence; ordinary main advancement and unrelated open PRs are not blockers.

Preserve the native Merge Gate, workload CI/MSRV, supply-chain and applicable qualification/governance gates, including registry-driven fast and full routes. Before adding CI shards or job fan-out for latency, measure the critical path and duplicated setup, compare unsharded or reuse-based alternatives, and justify the net benefit with equivalent proof scope.

Read the affected workload documentation, current accepted contracts and owning work item before changing it. Replace superseded implementation or policy directly while meeting real security, correctness and external obligations. Do not weaken verification or infer authorization from stale state.

All public repository artifacts, including commits, issues, pull requests,
logs and checkpoints, must be public-safe. Do not include credentials, tokens,
private prompts or transcripts, hidden reasoning, personal secrets,
confidential data or sensitive private-repository provenance. Preserve public
evidence using verified public-safe summaries. Only owner-authorized
maintainers may preserve restricted evidence in existing authorized private
records; never publish it here.
