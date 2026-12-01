#!/bin/sh
# Retain the provider's startup configuration; remove only the proven obsolete
# GC flag, and only when the selected JDK explicitly rejects that flag.
set -eu
: "${CATALINA_BASE:?provider CATALINA_BASE required}"
: "${JAVA_HOME:?selected JDK required}"
setenv="$CATALINA_BASE/bin/setenv.sh"
test -f "$setenv"
flag='-XX:+ScavengeBeforeFullGC'
if output="$("$JAVA_HOME/bin/java" "$flag" -version 2>&1)"; then
  printf '%s\n' "Selected JDK accepts provider GC flag; leaving configuration unchanged."
  exit 0
fi
case "$output" in
  *"Unrecognized VM option 'ScavengeBeforeFullGC'"*) ;;
  *) printf '%s\n' "$output" >&2; exit 1 ;;
esac
# The upstream template declares the flag on its own line. If it moved to a
# different shape, stop rather than edit a different setting or ignore flags.
count="$(grep -cE '^[[:space:]]*-XX:\+ScavengeBeforeFullGC[[:space:]]*$' "$setenv" || true)"
test "$count" -le 1
if [ "$count" -eq 1 ]; then
  sed -i -E '/^[[:space:]]*-XX:\+ScavengeBeforeFullGC[[:space:]]*$/d' "$setenv"
fi
if grep -Fq -- "$flag" "$setenv"; then
  echo "Unexpected provider GC option placement: $setenv" >&2
  exit 1
fi
printf '%s\n' "Verified unsupported provider option absent: $flag"
