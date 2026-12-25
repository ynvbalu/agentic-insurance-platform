ARG RUNTIME_BASE=patched
FROM eclipse-temurin:21-jre-alpine@sha256:5d7689f47d670aca766b9503a70bccc2d73b4eb9221ae8f714ae958313c4ce70 AS patched
RUN apk --no-cache upgrade

FROM ${RUNTIME_BASE}
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data && chmod 700 /data
COPY --chmod=0444 target/claims-runtime.jar /app/runtime.jar
USER 10001:10001
ENV CLAIMS_DIRECTORY=/data SERVER_ADDRESS=0.0.0.0
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD ["wget", "-q", "-T", "4", "-O", "/dev/null", "http://127.0.0.1:8080/ping"]
ENTRYPOINT ["java", "-jar", "/app/runtime.jar"]
