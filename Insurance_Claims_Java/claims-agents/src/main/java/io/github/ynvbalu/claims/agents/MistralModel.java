package io.github.ynvbalu.claims.agents;

import com.google.adk.models.BaseLlm;
import com.google.adk.models.langchain4j.LangChain4j;
import dev.langchain4j.model.mistralai.MistralAiChatModel;

import java.time.Duration;

/** Shared ADK model for the claims workflow. Callers supply the key privately. */
public final class MistralModel {
    public static final String NAME = "mistral-small-latest";

    private MistralModel() {}

    public static BaseLlm create(String apiKey) {
        return create(apiKey, MistralAiChatModel.builder().baseUrl("https://api.mistral.ai/v1"));
    }

    // Tests use the same adapter and serialization against a loopback HTTP server.
    static BaseLlm create(String apiKey, MistralAiChatModel.MistralAiChatModelBuilder builder) {
        if (apiKey == null || apiKey.isBlank()) {
            throw new IllegalArgumentException("MISTRAL_API_KEY is required");
        }
        var client = builder.apiKey(apiKey.strip())
                .modelName(NAME)
                .timeout(Duration.ofSeconds(60))
                .maxRetries(0)
                .logRequests(false)
                .logResponses(false)
                .build();
        return LangChain4j.builder().modelName(NAME).chatModel(client).build();
    }
}
