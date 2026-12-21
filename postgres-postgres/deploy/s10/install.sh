#!/usr/bin/env sh
set -eu

usage() {
  cat >&2 <<'EOF'
usage: install.sh --repo-sha <40-hex> --workload-bin <path> --controller-bin <path> [--server-root <path>] [--service-root <path>] [--shell-bin <absolute-path>]
EOF
  exit 64
}

server_root="${HOME:?HOME is required}/server"
service_root="${PREFIX:-}/var/service"
repo_sha=""
workload_bin=""
controller_bin=""
shell_bin=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --server-root)
      [ "$#" -ge 2 ] || usage
      server_root="$2"
      shift 2
      ;;
    --service-root)
      [ "$#" -ge 2 ] || usage
      service_root="$2"
      shift 2
      ;;
    --repo-sha)
      [ "$#" -ge 2 ] || usage
      repo_sha="$2"
      shift 2
      ;;
    --workload-bin)
      [ "$#" -ge 2 ] || usage
      workload_bin="$2"
      shift 2
      ;;
    --controller-bin)
      [ "$#" -ge 2 ] || usage
      controller_bin="$2"
      shift 2
      ;;
    --shell-bin)
      [ "$#" -ge 2 ] || usage
      shell_bin="$2"
      shift 2
      ;;
    *)
      usage
      ;;
  esac
done

case "$server_root" in
  /*) ;;
  *) echo "server root must be absolute: $server_root" >&2; exit 64 ;;
esac
case "$service_root" in
  /*) ;;
  *) echo "service root must be absolute: $service_root" >&2; exit 64 ;;
esac
case "$server_root$service_root" in
  *"'"*) echo "deployment paths must not contain single quotes" >&2; exit 64 ;;
esac
case "$repo_sha" in
  *[!0-9a-f]*|"") echo "repo SHA must be lowercase hexadecimal" >&2; exit 64 ;;
esac
[ "${#repo_sha}" -eq 40 ] || { echo "repo SHA must be exactly 40 hexadecimal characters" >&2; exit 64; }
[ -x "$workload_bin" ] || { echo "workload binary is not executable: $workload_bin" >&2; exit 66; }
[ -x "$controller_bin" ] || { echo "controller binary is not executable: $controller_bin" >&2; exit 66; }

if [ -z "$shell_bin" ]; then
  shell_bin=$(command -v sh 2>/dev/null || true)
fi
[ -n "$shell_bin" ] || { echo "unable to resolve shell binary; pass --shell-bin" >&2; exit 69; }
case "$shell_bin" in
  /*) ;;
  *) echo "shell binary must be an absolute path: $shell_bin" >&2; exit 64 ;;
esac
case "$shell_bin" in
  *[[:space:]]*) echo "shell binary path must not contain whitespace: $shell_bin" >&2; exit 64 ;;
esac
[ -x "$shell_bin" ] || { echo "shell binary is not executable: $shell_bin" >&2; exit 66; }

install_shell_asset() {
  source_path="$1"
  destination_path="$2"
  source_shebang=$(sed -n '1p' "$source_path")
  [ "$source_shebang" = '#!/usr/bin/env sh' ] || {
    echo "unexpected shell asset shebang in $source_path: $source_shebang" >&2
    exit 65
  }
  destination_tmp="$destination_path.tmp.$$"
  {
    printf '#!%s\n' "$shell_bin"
    sed '1d' "$source_path"
  } > "$destination_tmp"
  chmod 0755 "$destination_tmp"
  mv -f "$destination_tmp" "$destination_path"
}

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
deployment_base="$server_root/workloads/oxide-batch-workloads/postgres-postgres"
releases_root="$deployment_base/releases"
release_dir="$releases_root/$repo_sha"
current="$deployment_base/current"
config_root="$server_root/config/oxide-batch-workloads/postgres-postgres-endurance"
evidence_root="$server_root/evidence/oxide-batch-workloads"
log_root="$server_root/logs/oxide-batch-workloads/postgres-postgres-endurance"
state_root="$server_root/data/oxide-batch-workloads/postgres-postgres-endurance"
service_name="oxide-batch-postgres-endurance"
service_link="$service_root/$service_name"
disk_guard="$server_root/scripts/disk-guard.sh"

python3 -c 'import hashlib, sys, tomllib; sys.exit(0 if sys.version_info >= (3, 11) and callable(hashlib.file_digest) else 1)' \
  >/dev/null 2>&1 || { echo "Python 3.11+ is required for lockfile validation" >&2; exit 69; }
command -v git >/dev/null 2>&1 || { echo "Git is required for exact source validation" >&2; exit 69; }
metadata="$script_dir/install-metadata.py"

mkdir -p "$releases_root"
lock="$deployment_base/.install.lock"
if ! mkdir "$lock" 2>/dev/null; then
  echo "installation already locked; inspect $lock before doing anything" >&2
  exit 69
fi
stage=""
cleanup() {
  if [ -n "$stage" ]; then
    rm -rf -- "$stage"
  fi
  rmdir -- "$lock"
}
trap cleanup 0
trap 'exit 1' HUP INT TERM
pending="$deployment_base/.publish-pending"
if [ -e "$pending" ] || [ -L "$pending" ]; then
  echo "previous publication incomplete; inspect $pending and both pointers before retrying" >&2
  exit 69
fi
stage=$(mktemp -d "$releases_root/.stage.XXXXXX")
mkdir -p "$stage/bin" "$stage/etc" "$stage/service/log"

install -m 0755 "$workload_bin" "$stage/bin/postgres-postgres"
install -m 0755 "$controller_bin" "$stage/bin/postgres-postgres-endurancectl"
install_shell_asset "$script_dir/bin/device-control" "$stage/bin/device-control"
install_shell_asset "$script_dir/bin/pre-iteration-guard" "$stage/bin/pre-iteration-guard"
install_shell_asset "$script_dir/service/run" "$stage/service/run"
install_shell_asset "$script_dir/service/log/run" "$stage/service/log/run"
install -m 0644 /dev/null "$stage/service/down"
install -m 0644 /dev/null "$stage/etc/cutover-lock-v1"

campaign_config="$config_root/campaign.env"

cat > "$stage/etc/runtime.env" <<EOF
OXIDE_SERVER_ROOT='$server_root'
OXIDE_DEPLOYMENT_BASE='$deployment_base'
OXIDE_CONFIG_ROOT='$config_root'
OXIDE_EVIDENCE_ROOT='$evidence_root'
OXIDE_LOG_ROOT='$log_root'
OXIDE_STATE_ROOT='$state_root'
OXIDE_SERVICE_ROOT='$service_root'
OXIDE_SERVICE_NAME='$service_name'
OXIDE_DISK_GUARD='$disk_guard'
EOF
chmod 0600 "$stage/etc/runtime.env"
python3 "$metadata" receipt "$script_dir" "$repo_sha" "$stage" "$shell_bin"
chmod 0644 "$stage/deployment.json"

if [ -e "$release_dir" ] || [ -L "$release_dir" ]; then
  python3 "$metadata" same-release "$release_dir" "$stage"
  printf 'deployment_unchanged=%s\n' "$release_dir"
  exit 0
fi

require_inactive() {
  if [ -e "$state_root/controller.pid" ] || [ -L "$state_root/controller.pid" ]; then
    echo "controller PID marker exists; refusing to switch releases" >&2
    exit 69
  fi
  if [ -e "$current" ] || [ -L "$current" ] || [ -e "$service_link" ] || [ -L "$service_link" ]; then
    if ! { [ -L "$current" ] && [ -d "$current/service" ] && [ -L "$service_link" ] &&
           [ -d "$service_link" ] &&
           [ "$(CDPATH='' cd -- "$current/service" && pwd -P)" = "$(CDPATH='' cd -- "$service_link" && pwd -P)" ] &&
           status=$(LC_ALL=C sv status "$service_link" 2>&1); }; then
      echo "current deployment and runit service are not both verified; refusing to switch" >&2
      exit 69
    fi
    if [ ! -f "$current/etc/cutover-lock-v1" ]; then
      echo "the previous controller does not share the cutover lock; quiesce and unregister it before migration" >&2
      exit 69
    fi
    # The status may append the log service after a semicolon. Only the
    # controller's state and intent determine whether it is safe to switch.
    case "${status%%;*}" in
      down:*"want up"*) echo "runit has a pending controller start; refusing to switch" >&2; exit 69 ;;
      down:*) ;;
      *) echo "runit service is not confirmed down; refusing to switch" >&2; exit 69 ;;
    esac
  fi
}

require_inactive
mkdir -p "$config_root" "$evidence_root" "$log_root" "$state_root" "$service_root"
if [ ! -e "$log_root/config" ]; then
  install -m 0644 "$script_dir/svlogd.config" "$log_root/config"
fi
if [ ! -e "$campaign_config" ]; then
  install -m 0600 "$script_dir/campaign.env.example" "$campaign_config"
fi

require_inactive
chmod 0755 "$stage"
# A release can become visible before both pointers are published. Keep this
# record on failure so a retry cannot falsely report a successful no-op.
(umask 077; set -C; printf '%s\n' "$repo_sha" > "$pending")
mv -- "$stage" "$release_dir"
stage=""
python3 "$metadata" publish-links "$release_dir" "$current" "$service_link"
rm -- "$pending"

printf 'installed_release=%s\n' "$release_dir"
printf 'current=%s\n' "$current"
printf 'service=%s\n' "$service_link"
printf 'campaign_config=%s\n' "$campaign_config"
printf 'evidence_root=%s\n' "$evidence_root"
printf 'raw_log_root=%s\n' "$log_root"
