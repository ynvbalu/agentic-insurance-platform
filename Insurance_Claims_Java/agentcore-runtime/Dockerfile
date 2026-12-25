FROM eclipse-temurin:21-jre-noble@sha256:24993b031606539deb2743c4623a63285995177fcabbf8f99378a241dddab5f7
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data && chmod 700 /data
COPY --chmod=0444 target/claims-runtime.jar /app/runtime.jar
USER 10001:10001
ENV CLAIMS_DIRECTORY=/data SERVER_ADDRESS=0.0.0.0
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/runtime.jar"]
