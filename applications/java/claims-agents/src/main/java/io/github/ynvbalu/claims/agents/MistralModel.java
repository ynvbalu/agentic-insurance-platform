package io.github.ynvbalu.claims.agents;

import com.google.adk.models.BaseLlm;
import io.github.ynvbalu.claims.observability.ClaimSpan;
import dev.langchain4j.exception.RateLimitException;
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
    public static final String NAME = "mistral-medium-3-5";
    static final Duration TIMEOUT = Duration.ofSeconds(60);

    private MistralModel() {}

    private static MistralAiChatModel.MistralAiChatModelBuilder clientBuilder() {
        return MistralAiChatModel.builder().baseUrl("https://api.mistral.ai/v1").timeout(TIMEOUT);
    }

    public static BaseLlm create(String apiKey) {
        return create(apiKey, clientBuilder());
    }

    /** The resolver must only return evidence authorized for this claim. */
    public static BaseLlm withPhotos(String apiKey, Function<String, byte[]> resolver) {
        return withPhotos(apiKey, resolver, clientBuilder());
    }

    static BaseLlm withPhotos(String apiKey, Function<String, byte[]> resolver,
                              MistralAiChatModel.MistralAiChatModelBuilder builder) {
        var model = create(apiKey, builder);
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
        if (apiKey == null || apiKey.isBlank()) {
            throw new IllegalArgumentException("MISTRAL_API_KEY is required");
        }
        var client = builder.apiKey(apiKey.strip())
                .modelName(NAME)
                .temperature(0.0)
                .randomSeed(42)
                .httpClientBuilder(new MistralHttp())
                .maxRetries(0)
                .logRequests(false)
                .logResponses(false)
                .build();
        return LangChain4j.builder().modelName(NAME).chatModel(new MistralImages(client)).build();
    }

    /** Use one client for text and photos. The standalone policy tool owns its own retry policy. */
    public static BaseLlm runtime(String apiKey) {
        checkModel(System.getenv("MISTRAL_MODEL"));
        return runtime(apiKey, clientBuilder());
    }

    static void checkModel(String configured) {
        if (configured != null && !configured.isBlank() && !NAME.equals(configured.strip())) {
            throw new IllegalArgumentException("MISTRAL_MODEL must be " + NAME);
        }
    }

    static BaseLlm runtime(String apiKey, MistralAiChatModel.MistralAiChatModelBuilder builder) {
        return new RuntimeModel(create(apiKey, builder));
    }

    private static final class RuntimeModel extends BaseLlm {
        private final BaseLlm client;

        RuntimeModel(BaseLlm client) {
            super(NAME);
            this.client = client;
        }

        @Override public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
            if (stream) throw new UnsupportedOperationException("Live streaming is unavailable");
            return generate(this, request, 0);
        }

        @Override public BaseLlmConnection connect(LlmRequest request) { return client.connect(request); }
    }

    static Flowable<LlmResponse> generate(BaseLlm model, LlmRequest request, int photos) {
        var parent = ClaimSpan.current();
        if (!(model instanceof RuntimeModel runtime)) return attempt(parent, model, request, photos, 1);
        return attempt(parent, runtime.client, request, photos, 1).onErrorResumeNext(error -> {
            if (!unavailable(error)) return Flowable.error(error);
            return attempt(parent, runtime.client, request, photos, 2);
        });
    }

    private static Flowable<LlmResponse> attempt(ClaimSpan parent, BaseLlm model, LlmRequest request,
                                                  int photos, int number) {
        if (!parent.active()) return Flowable.defer(() -> model.generateContent(request, false));
        return Flowable.using(() -> parent.generation(photos, model.model(), number),
                call -> Flowable.defer(() -> model.generateContent(request, false))
                        .doOnNext(response -> {
                            response.usageMetadata().ifPresent(usage -> call.usage(
                                    usage.promptTokenCount().orElse(null), usage.candidatesTokenCount().orElse(null),
                                    usage.totalTokenCount().orElse(null)));
                            if (response.content().map(content -> content.text()).orElse("").isBlank()) {
                                call.result(ClaimSpan.Result.MISSING_OUTPUT);
                            }
                        })
                        .doOnError(error -> failed(call, error)), ClaimSpan::close);
    }

    private static void failed(ClaimSpan call, Throwable error) {
        call.result(ClaimSpan.Result.FAILED);
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof TimeoutException || cause instanceof java.util.concurrent.TimeoutException) {
                call.retry(ClaimSpan.Retry.TIMEOUT);
            } else if (cause instanceof InternalServerException) {
                call.retry(ClaimSpan.Retry.SERVER_ERROR);
            } else if (cause instanceof RateLimitException) {
                call.retry(ClaimSpan.Retry.RATE_LIMIT);
            }
        }
    }

    private static boolean unavailable(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof InternalServerException || cause instanceof TimeoutException
                    || cause instanceof java.util.concurrent.TimeoutException) return true;
        }
        return false;
    }
}
