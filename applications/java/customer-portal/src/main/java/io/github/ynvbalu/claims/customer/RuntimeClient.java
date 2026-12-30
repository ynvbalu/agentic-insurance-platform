package io.github.ynvbalu.claims.customer;

import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.github.ynvbalu.claims.observability.TraceHeaders;
import software.amazon.awssdk.core.SdkBytes;
import software.amazon.awssdk.core.sync.ResponseTransformer;
import software.amazon.awssdk.http.urlconnection.UrlConnectionHttpClient;
import software.amazon.awssdk.services.bedrockagentcore.BedrockAgentCoreClient;
import software.amazon.awssdk.services.bedrockagentcore.model.InvokeAgentRuntimeRequest;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.UUID;

/** A request ID is owned by the portal. Never retry model invocations automatically. */
interface RuntimeClient extends AutoCloseable {
    record Response(int status, byte[] json) {}
    Response send(UUID session, byte[] request) throws IOException, InterruptedException;

    @Override
    default void close() {}

    static RuntimeClient local(int port, ClaimsTelemetry telemetry) {
        if (port < 1 || port > 65535) throw new IllegalArgumentException("Invalid local port");
        var endpoint = URI.create("http://127.0.0.1:" + port + "/invocations");
        var client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();
        return new RuntimeClient() {
            @Override
            public Response send(UUID session, byte[] data) throws IOException, InterruptedException {
                var builder = HttpRequest.newBuilder(endpoint).timeout(Duration.ofSeconds(300))
                        .header("Content-Type", "application/json")
                        .header("X-Amzn-Bedrock-AgentCore-Runtime-Session-Id", session.toString())
                        .POST(HttpRequest.BodyPublishers.ofByteArray(data));
                if (telemetry.enabled()) TraceHeaders.inject(builder);
                var request = builder.build();
                var response = client.send(request, HttpResponse.BodyHandlers.ofByteArray());
                return new Response(response.statusCode(), response.body());
            }

            @Override
            public void close() { client.close(); }
        };
    }

    static RuntimeClient remote(String arn, ClaimsTelemetry telemetry) {
        if (!arn.matches("arn:aws:bedrock-agentcore:us-east-2:[0-9]{12}:runtime/[A-Za-z0-9_-]+")) {
            throw new IllegalArgumentException("Invalid runtime configuration");
        }
        var client = BedrockAgentCoreClient.builder().httpClientBuilder(UrlConnectionHttpClient.builder()
                .connectionTimeout(Duration.ofSeconds(5)).socketTimeout(Duration.ofSeconds(300)))
                .overrideConfiguration(cfg -> cfg.apiCallTimeout(Duration.ofSeconds(305))
                        .retryStrategy(software.amazon.awssdk.retries.StandardRetryStrategy.builder()
                                .maxAttempts(1).build())).build();
        return signed(client, arn, telemetry);
    }

    static RuntimeClient signed(BedrockAgentCoreClient client, String arn, ClaimsTelemetry telemetry) {
        return new RuntimeClient() {
            @Override
            public Response send(UUID session, byte[] data) {
                var request = InvokeAgentRuntimeRequest.builder().agentRuntimeArn(arn)
                        .runtimeSessionId(session.toString()).contentType("application/json")
                        .accept("application/json").payload(SdkBytes.fromByteArray(data));
                if (telemetry.enabled()) TraceHeaders.inject(request::traceParent);
                var result = client.invokeAgentRuntime(request.build(), ResponseTransformer.toBytes());
                return new Response(result.response().sdkHttpResponse().statusCode(), result.asByteArray());
            }

            @Override
            public void close() { client.close(); }
        };
    }
}
