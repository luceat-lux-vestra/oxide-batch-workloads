#!/bin/sh
# Executed inside the running provider container, not just during image build.
set -eu
expected="${1:?resolved Java LTS major required}"
case "$expected" in ''|*[!0-9]*) exit 1;; esac
settings="$(/opt/workloads-java/bin/java -XshowSettings:properties -version 2>&1)"
actual="$(printf '%s\n' "$settings" | awk '$1 == "java.specification.version" && $2 == "=" {print $3}')"
test "$actual" = "$expected"
expected_exe="$(readlink -f /opt/workloads-java/bin/java)"
matches=0
for command in /proc/[0-9]*/cmdline; do
  if tr '\000' '\n' < "$command" 2>/dev/null | grep -Fxq 'org.apache.catalina.startup.Bootstrap'; then
    process="${command%/cmdline}"
    exe="$(readlink -f "$process/exe")"
    test "$exe" = "$expected_exe" || { echo "Tomcat is running a different JVM: $exe" >&2; exit 1; }
    matches=$((matches + 1))
    printf 'Kill Bill Tomcat PID=%s Java major=%s executable=%s\n' "${process##*/}" "$actual" "$exe"
  fi
done
test "$matches" -eq 1 || { echo "Expected exactly one live Tomcat JVM, found $matches" >&2; exit 1; }
/opt/workloads-java/bin/java -version
