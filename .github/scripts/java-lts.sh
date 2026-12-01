#!/usr/bin/env bash
# CI supplies the run-level LTS. Local validation and OCI builds resolve it if absent.
resolve_java_lts() (
  set -euo pipefail
  major="$(curl --disable --fail --silent --show-error --proto '=https' --connect-timeout 10 --max-time 30 https://api.adoptium.net/v3/info/available_releases | jq -er '
    if (.most_recent_lts | type) == "number"
       and (.available_lts_releases | type) == "array"
       and (.available_lts_releases | length) > 0
       and all(.available_lts_releases[]; type == "number" and . > 0 and floor == .)
       and .most_recent_lts == (.available_lts_releases | max)
    then .most_recent_lts else error("invalid Java LTS metadata") end
  ')"
  [[ "$major" =~ ^[1-9][0-9]*$ ]]
  printf '%s\n' "$major"
)

select_java_lts() {
  if [[ -z "${JAVA_LTS_MAJOR:-}" ]]; then
    JAVA_LTS_MAJOR="$(resolve_java_lts)" || return 1
  fi
  [[ "$JAVA_LTS_MAJOR" =~ ^[1-9][0-9]*$ ]] || { echo "Invalid Java LTS major" >&2; return 1; }
  export JAVA_LTS_MAJOR
  export JAVA_LTS_NEXT_MAJOR="$((JAVA_LTS_MAJOR + 1))"
}

require_java_lts() {
  select_java_lts || return 1
  [[ -n "${JAVA_HOME:-}" && -x "$JAVA_HOME/bin/java" && -x "$JAVA_HOME/bin/javac" ]] ||
    { echo "JAVA_HOME must point to the selected LTS JDK" >&2; return 1; }
  [[ -z "${JAVA_TOOL_OPTIONS:-}" && -z "${_JAVA_OPTIONS:-}" && -z "${JDK_JAVA_OPTIONS:-}" ]] ||
    { echo "Ambient JVM tuning flags are forbidden" >&2; return 1; }
  export PATH="$JAVA_HOME/bin:$PATH"
  local settings java_major javac_major
  settings="$(java -XshowSettings:properties -version 2>&1)" || return 1
  java_major="$(awk '$1 == "java.specification.version" && $2 == "=" {print $3}' <<<"$settings")"
  javac_major="$(javac -version 2>&1 | sed -n '1s/^javac \([0-9][0-9]*\).*/\1/p')" || return 1
  [[ "$java_major" == "$JAVA_LTS_MAJOR" && "$javac_major" == "$JAVA_LTS_MAJOR" ]] ||
    { echo "Expected LTS $JAVA_LTS_MAJOR; java=$java_major javac=$javac_major" >&2; return 1; }
  java -version
  javac -version
  mvn -version
}
