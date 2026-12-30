package io.github.ynvbalu.claims.agents;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import dev.langchain4j.http.client.HttpRequest;
import dev.langchain4j.http.client.SuccessfulHttpResponse;
import dev.langchain4j.http.client.jdk.JdkHttpClient;
import dev.langchain4j.http.client.jdk.JdkHttpClientBuilder;

/** LangChain4j 1.23 has no Mistral parallel_tool_calls option. Keep tool turns serial like Python. */
final class MistralHttp extends JdkHttpClientBuilder {
    private static final ObjectMapper JSON = new ObjectMapper();

    @Override public JdkHttpClient build() {
        return new JdkHttpClient(this) {
            @Override public SuccessfulHttpResponse execute(HttpRequest request) {
                return super.execute(serialTools(request));
            }
        };
    }

    private static HttpRequest serialTools(HttpRequest request) {
        try {
            var body = (ObjectNode) JSON.readTree(request.body());
            body.put("parallel_tool_calls", false);
            return HttpRequest.builder().method(request.method()).url(request.url()).headers(request.headers())
                    .body(JSON.writeValueAsString(body)).build();
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Invalid Mistral request");
        }
    }
}
