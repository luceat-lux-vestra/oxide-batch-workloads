# Workload-owned allocator proof selection. Sourced by ci/validate.
# No side effects until an explicit validation function is invoked.

allocator_host_target() {
  local target
  target="$(rustc -vV | sed -n 's/^host: //p')"
  [[ -n "$target" ]] || {
    echo "::error::rustc -vV did not report host target" >&2
    return 1
  }
  printf '%s\n' "$target"
}

allocator_smoke_fixture() {
  cargo run --locked -q -p postgres-postgres -- reset
  cargo run --locked -q -p postgres-postgres -- seed --rows 127 --seed 266
}

allocator_smoke_case() {
  local allocator="$1" feature="$2"
  local import_name="ci_allocator_${allocator}"
  local -a cargo_args=(--locked -q -p postgres-postgres --no-default-features)
  if [[ "$feature" != "-" ]]; then
    cargo_args+=(--features "$feature")
  fi
  cargo test "${cargo_args[@]}" --lib allocator::tests::selected_allocator_matches_build_feature
  cargo run "${cargo_args[@]}" -- run --import-name "$import_name" --chunk-size 32 --reader paging --page-size 17
  cargo run "${cargo_args[@]}" -- verify --import-name "$import_name"
}

run_system_allocator_smoke() {
  echo "allocator smoke: system/default only"
  allocator_smoke_fixture
  allocator_smoke_case system -
}

run_allocator_variant_smoke() {
  echo "allocator qualification: target-qualified registry candidates"
  local target active pairs telemetry allocator feature left_feature right_feature output
  target="$(allocator_host_target)"
  # Assignments propagate registry failures; process substitution can hide them.
  active="$(python3 benchmark/allocator_registry.py --active-lines --target "$target")"
  pairs="$(python3 benchmark/allocator_registry.py --replacement-pairs-lines --target "$target")"
  telemetry="$(python3 benchmark/allocator_registry.py --telemetry-lines --target "$target")"
  [[ -n "$active" && -n "$pairs" && -n "$telemetry" ]] || {
    echo "::error::incomplete allocator qualification projection for $target" >&2
    return 1
  }

  allocator_smoke_fixture
  while IFS='|' read -r allocator feature; do
    [[ -n "$allocator" && -n "$feature" ]] || return 1
    allocator_smoke_case "$allocator" "$feature"
  done <<< "$active"

  while IFS='|' read -r left_feature right_feature; do
    [[ -n "$left_feature" && -n "$right_feature" ]] || return 1
    if output="$(cargo check --locked --color never -p postgres-postgres --no-default-features --features "$left_feature,$right_feature" 2>&1)"; then
      echo "::error::allocator features must be mutually exclusive: $left_feature,$right_feature" >&2
      return 1
    fi
    # A toolchain, dependency, or unrelated compilation failure is not a
    # successful mutual-exclusion proof. Require the const-evaluation error
    # header, not merely a source excerpt containing the assertion message.
    if ! grep -Eq '^error\[E0080\]: .*allocator features are mutually exclusive$' <<< "$output"; then
      printf '%s\n' "$output" >&2
      echo "::error::missing expected allocator mutual-exclusion diagnostic" >&2
      return 1
    fi
  done <<< "$pairs"

  echo "allocator native telemetry smoke: wired registry features execute their native snapshot API"
  while IFS='|' read -r allocator feature; do
    [[ -n "$allocator" && -n "$feature" ]] || return 1
    cargo test --locked -q -p postgres-postgres --no-default-features --features "$feature" \
      --lib allocator_telemetry::tests::selected_native_snapshot_is_structured
  done <<< "$telemetry"
}

run_allocator_msrv_stage() {
  local target active telemetry allocator feature
  target="$(allocator_host_target)"
  active="$(python3 benchmark/allocator_registry.py --active-lines --target "$target")"
  telemetry="$(python3 benchmark/allocator_registry.py --telemetry-lines --target "$target")"
  [[ -n "$active" && -n "$telemetry" ]] || return 1

  while IFS='|' read -r allocator feature; do
    [[ -n "$allocator" && -n "$feature" ]] || return 1
    [[ "$feature" == "-" ]] && continue
    cargo check --locked -p postgres-postgres --no-default-features --features "$feature"
  done <<< "$active"

  while IFS='|' read -r allocator feature; do
    [[ -n "$allocator" && -n "$feature" ]] || return 1
    cargo check --locked -p postgres-postgres --no-default-features --features "$feature"
  done <<< "$telemetry"
}
