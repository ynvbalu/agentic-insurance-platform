ARG JAVA_BASE=patched
FROM eclipse-temurin:21-jre-alpine@sha256:5d7689f47d670aca766b9503a70bccc2d73b4eb9221ae8f714ae958313c4ce70 AS patched
RUN apk --no-cache upgrade

FROM ${JAVA_BASE} AS service
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data && chmod 700 /data
ENV CLAIMS_DIRECTORY=/data SERVER_PORT=8080 SERVER_ADDRESS=0.0.0.0
USER 10001:10001
EXPOSE 8080

FROM service AS aws-portal
COPY --chmod=0444 customer-portal/target/claims-customer.jar /app/client_portal.jar
COPY --chmod=0444 adjuster-portal/target/claims-adjuster.jar /app/adjuster_portal.jar
ENV CLAIMS_AWS_IMAGE=1
HEALTHCHECK --interval=10s --timeout=5s --start-period=45s --retries=3 \
    CMD ["wget", "-q", "-T", "4", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
ENTRYPOINT ["sh","-ec","case \"$PORTAL\" in client_portal|adjuster_portal) exec java -jar /app/\"$PORTAL\".jar ;; *) exit 64 ;; esac"]

FROM service AS agentcore
COPY --chmod=0444 agentcore-runtime/target/claims-runtime.jar /app/runtime.jar
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
    CMD ["wget", "-q", "-T", "4", "-O", "/dev/null", "http://127.0.0.1:8080/ping"]
ENTRYPOINT ["java", "-jar", "/app/runtime.jar"]
