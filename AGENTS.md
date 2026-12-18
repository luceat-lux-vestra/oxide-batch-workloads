# AGENTS.md

Read and apply these repository-local authorities before work:

- [EG-AI-001 execution policy](docs/engineering/agent-execution-policy.md): EG-AI-001 (v2) — 3-layer model (Layer 1 + Layer 3 active; no local Layer 2 contract), authorization, bounded work units, review isolation, replacement-first design, native CI observation, and anti-hardcoding.
- [Agent recovery](docs/engineering/agent-recovery.md)
- [Workload validation policy](docs/engineering/workloads-agent-policy.md)
- [Native repository governance](GOVERNANCE.md)
- [Dependency lifecycle](.github/dependency-update-policy.json), [workload contract](.github/WORKLOAD_CONTRACT.md), and [evidence contract](.github/EVIDENCE_CONTRACT.md).

This is an independent consumer validation suite for **published OxideBatch releases**, not the framework source tree. Every real workload must depend on an exact published OxideBatch version and commit its Cargo-generated lockfile resolving the public registry. No path/git/workspace override, patch, modified vendoring or unpublished framework artifact may satisfy validation. Never hand-edit lockfiles or patch framework source here to obtain a pass. The workload policy owns the precise provenance, verification and evidence obligations.

EG-AI-001 and recovery own the shared execution lifecycle; domain and native governance policies own their specific contracts, not competing authorization procedures. Resolve actual conflicts before consequential work. Independent owners reconcile their own refs and evidence; ordinary main advancement and unrelated open PRs are not blockers.

Read the affected workload documentation, current accepted contracts and owning work item before changing it. Replace superseded implementation or policy directly while meeting real security, correctness and external obligations. Do not weaken verification or infer authorization from stale state.
