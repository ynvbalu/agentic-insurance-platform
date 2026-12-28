package io.github.ynvbalu.claims.agents;

import com.google.adk.models.BaseLlm;
import com.google.adk.models.BaseLlmConnection;
import com.google.adk.models.LlmRequest;
import com.google.adk.models.LlmResponse;
import com.google.adk.models.langchain4j.LangChain4j;
import dev.langchain4j.exception.InternalServerException;
import dev.langchain4j.exception.TimeoutException;
import dev.langchain4j.model.mistralai.MistralAiChatModel;
import io.reactivex.rxjava3.core.Flowable;

import java.time.Duration;
import java.util.function.Function;

/** Shared ADK model for the claims workflow. Callers supply the key privately. */
public final class MistralModel {
    public static final String NAME = "mistral-small-latest";
    public static final String VISION_NAME = "mistral-medium-latest";

    private MistralModel() {}

    private static MistralAiChatModel.MistralAiChatModelBuilder clientBuilder() {
        return MistralAiChatModel.builder().baseUrl("https://api.mistral.ai/v1").timeout(Duration.ofSeconds(60));
    }

    public static BaseLlm create(String apiKey) {
        return create(apiKey, clientBuilder());
    }

    public static BaseLlm vision(String apiKey) {
        return create(apiKey, clientBuilder(), VISION_NAME);
    }

    /** The resolver must only return evidence authorized for this claim. */
    public static BaseLlm withPhotos(String apiKey, Function<String, byte[]> resolver) {
        return withPhotos(apiKey, resolver, clientBuilder());
    }

    static BaseLlm withPhotos(String apiKey, Function<String, byte[]> resolver,
                              MistralAiChatModel.MistralAiChatModelBuilder builder) {
        var model = create(apiKey, builder, VISION_NAME);
        return new BaseLlm(model.model()) {
            @Override
            public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
                return Flowable.defer(() -> model.generateContent(PhotoRequest.prepare(request, resolver), stream));
            }

            @Override
            public BaseLlmConnection connect(LlmRequest request) {
                throw new UnsupportedOperationException("Live streaming is unavailable");
            }
        };
    }

    // Tests use the same adapter and serialization against a loopback HTTP server.
    static BaseLlm create(String apiKey, MistralAiChatModel.MistralAiChatModelBuilder builder) {
        return create(apiKey, builder, NAME);
    }

    /** Runtime text calls only. The standalone policy tool owns its own retry policy. */
    public static BaseLlm runtimeText(String apiKey) {
        return runtimeText(apiKey, clientBuilder());
    }

    static BaseLlm runtimeText(String apiKey, MistralAiChatModel.MistralAiChatModelBuilder builder) {
        var small = create(apiKey, builder, NAME);
        var medium = create(apiKey, builder, VISION_NAME);
        return new BaseLlm(NAME) {
            @Override
            public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
                if (stream) return small.generateContent(request, true);
                // Retry only the failed model call, never an ADK turn or a claim tool.
                return Flowable.defer(() -> small.generateContent(request, false))
                        .onErrorResumeNext(error -> {
                            if (!unavailable(error)) return Flowable.error(error);
                            System.getLogger(MistralModel.class.getName()).log(System.Logger.Level.WARNING,
                                    "Mistral Small unavailable. Retrying text once with Mistral Medium.");
                            return medium.generateContent(request.toBuilder().model(VISION_NAME).build(), false);
                        });
            }

            @Override
            public BaseLlmConnection connect(LlmRequest request) {
                return small.connect(request);
            }
        };
    }

    private static boolean unavailable(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof InternalServerException || cause instanceof TimeoutException
                    || cause instanceof java.util.concurrent.TimeoutException) return true;
        }
        return false;
    }

    private static BaseLlm create(String apiKey, MistralAiChatModel.MistralAiChatModelBuilder builder,
                                  String modelName) {
        if (apiKey == null || apiKey.isBlank()) {
            throw new IllegalArgumentException("MISTRAL_API_KEY is required");
        }
        var client = builder.apiKey(apiKey.strip())
                .modelName(modelName)
                .maxRetries(0)
                .logRequests(false)
                .logResponses(false)
                .build();
        return LangChain4j.builder().modelName(modelName).chatModel(new MistralImages(client)).build();
    }
}
