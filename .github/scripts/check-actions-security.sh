#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TOOLS_DIR="${RUNNER_TEMP:-$(mktemp -d)}/oxide-batch-workloads-actions-security"
mkdir -p "$TOOLS_DIR"

# Native gomod Dependabot owns actionlint. The maintained install-action
# supplies the checksum-verified zizmor executable.
(
  cd "$ROOT/.github/tools/actionlint"
  go build -mod=mod -o "$TOOLS_DIR/actionlint" github.com/rhysd/actionlint/cmd/actionlint
)
"$TOOLS_DIR/actionlint" -version
zizmor --version

# The current actionlint release does not yet parse GitHub's documented `$/...` self-repository
# syntax for reusable workflow calls (rhysd/actionlint#711). Keep the canonical
# GitHub syntax and suppress only that known parser diagnostic until upstream ships support.
"$TOOLS_DIR/actionlint" \
  -ignore 'reusable workflow call "\$/\.github/workflows/.+" at "uses" is not following the format' \
  "$ROOT"/.github/workflows/*.yml
zizmor --no-online-audits --format plain "$ROOT"/.github/workflows/

echo "workflow semantic/security scanners: PASS"
