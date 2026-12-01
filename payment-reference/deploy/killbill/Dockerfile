ARG JAVA_LTS_MAJOR
FROM maven:3-eclipse-temurin-${JAVA_LTS_MAJOR} AS plugin-build
ARG JAVA_LTS_MAJOR

WORKDIR /src
COPY payment-reference/adapters/killbill-payment-sandbox/pom.xml ./pom.xml
COPY payment-reference/adapters/killbill-payment-sandbox/src ./src
RUN set -eu; settings="$(java -XshowSettings:properties -version 2>&1)"; \
    major="$(printf '%s\n' "$settings" | awk '$1 == "java.specification.version" && $2 == "=" {print $3}')"; \
    test "$major" = "$JAVA_LTS_MAJOR"; \
    test -x /opt/java/openjdk/bin/java; \
    java -version; \
    mvn -B -ntp verify; \
    test -f target/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar

FROM killbill/killbill:0.24.22
ARG JAVA_LTS_MAJOR

# Keep the provider release and entrypoint; use the exact builder JDK in Tomcat.
COPY --from=plugin-build /opt/java/openjdk /opt/workloads-java
ENV JAVA_HOME=/opt/workloads-java
ENV JRE_HOME=/opt/workloads-java
ENV PATH="/opt/workloads-java/bin:${PATH}"
RUN set -eu; settings="$(java -XshowSettings:properties -version 2>&1)"; \
    major="$(printf '%s\n' "$settings" | awk '$1 == "java.specification.version" && $2 == "=" {print $3}')"; \
    test "$major" = "$JAVA_LTS_MAJOR"; \
    test "$(command -v java)" = "$JAVA_HOME/bin/java"; \
    java -version

COPY payment-reference/deploy/killbill/prepare-jvm.sh /tmp/prepare-killbill-jvm.sh
# The provider image runs as its non-root Tomcat owner. /tmp is sticky and the
# COPY above is root-owned, so execute the verified helper without unlinking it.
RUN sh /tmp/prepare-killbill-jvm.sh

COPY --from=plugin-build /src/target/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar /tmp/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar

RUN "$KPM_INSTALL_DIR/kpm-latest/kpm" install_java_plugin payment-sandbox \
      --from-source-file=/tmp/killbill-payment-sandbox-plugin-0.1.0-SNAPSHOT.jar \
      --version=0.1.0-SNAPSHOT \
      --destination="$KILLBILL_INSTALL_DIR/bundles"
