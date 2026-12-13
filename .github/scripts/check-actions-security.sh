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
# Share the production options with the rejection probe so a broadened
# suppression cannot hide the very diagnostic used to qualify actionlint.
actionlint_args=(
  -ignore 'reusable workflow call "\$/\.github/workflows/.+" at "uses" is not following the format'
)
# Use the same optional repository configuration in both contexts, even when
# the temporary fixture is outside the checkout. Native defaults apply if absent.
for config in "$ROOT/.github/actionlint.yaml" "$ROOT/.github/actionlint.yml"; do
  if [ -f "$config" ]; then
    actionlint_args+=(-config-file "$config")
    break
  fi
done
"$TOOLS_DIR/actionlint" "${actionlint_args[@]}" "$ROOT"/.github/workflows/*.yml
zizmor --no-online-audits --format plain "$ROOT"/.github/workflows/

# The actual scanner binaries can change with the managed toolchain or installer.
# Keep their minimal detection probes in this job, not a separate audit workflow.
fixture_dir="$TOOLS_DIR/negative/.github/workflows"
mkdir -p "$fixture_dir"
cat > "$fixture_dir/unsafe.yml" <<'YAML'
name: Deliberately Unsafe
on: push
permissions: write-all
jobs:
  unsafe:
    runs-on: ubuntu-nonexistent-runner
    steps:
      - uses: actions/checkout@v4
YAML

actionlint_status=0
actionlint_output="$("$TOOLS_DIR/actionlint" "${actionlint_args[@]}" -no-color "$fixture_dir/unsafe.yml" 2>&1)" || actionlint_status=$?
if [ "$actionlint_status" -eq 0 ] || ! grep -q 'runner-label' <<<"$actionlint_output"; then
  echo "actionlint negative control did not prove the expected finding" >&2
  printf '%s\n' "$actionlint_output" >&2
  exit 1
fi

zizmor_status=0
zizmor_output="$(zizmor --no-online-audits --format plain --no-progress "$fixture_dir" 2>&1)" || zizmor_status=$?
if [ "$zizmor_status" -eq 0 ] || ! grep -q 'unpinned-uses' <<<"$zizmor_output"; then
  echo "zizmor negative control did not prove the expected finding" >&2
  printf '%s\n' "$zizmor_output" >&2
  exit 1
fi

echo "workflow semantic/security scanners: PASS"
