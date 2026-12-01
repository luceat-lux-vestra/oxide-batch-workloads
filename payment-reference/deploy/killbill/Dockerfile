FROM maven:3-eclipse-temurin-25 AS plugin-build

WORKDIR /src
COPY payment-reference/adapters/killbill-payment-sandbox/pom.xml ./pom.xml
COPY payment-reference/adapters/killbill-payment-sandbox/src ./src
RUN mvn -B -ntp verify \
    && test -f target/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar

RUN set -eu; settings="$(java -XshowSettings:properties -version 2>&1)"; \
    major="$(printf '%s\n' "$settings" | awk '$1 == "java.specification.version" && $2 == "=" {print $3}')"; \
    case "$major" in ''|*[!0-9]*) echo "Cannot determine build Java feature version" >&2; exit 1;; esac; \
    printf '%s\n' "$major" > /tmp/plugin-java-release; \
    java -version

FROM killbill/killbill:0.24.22

COPY --from=plugin-build /tmp/plugin-java-release /tmp/plugin-java-release
RUN set -eu; settings="$(java -XshowSettings:properties -version 2>&1)"; \
    runtime="$(printf '%s\n' "$settings" | awk '$1 == "java.specification.version" && $2 == "=" {print $3}')"; \
    target="$(cat /tmp/plugin-java-release)"; \
    case "$runtime" in ''|*[!0-9]*) echo "Cannot determine provider Java feature version" >&2; exit 1;; esac; \
    case "$target" in ''|*[!0-9]*) echo "Invalid plugin Java target" >&2; exit 1;; esac; \
    java -version; \
    printf 'Kill Bill runtime Java=%s; plugin compile target=%s\n' "$runtime" "$target"; \
    if [ "$runtime" -lt "$target" ]; then echo "Provider JVM cannot load the selected plugin Java target" >&2; exit 1; fi; \
    rm /tmp/plugin-java-release

COPY --from=plugin-build /src/target/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar /tmp/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar

RUN "$KPM_INSTALL_DIR/kpm-latest/kpm" install_java_plugin payment-sandbox \
      --from-source-file=/tmp/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar \
      --version=0.1.0-SNAPSHOT \
      --destination="$KILLBILL_INSTALL_DIR/bundles"
