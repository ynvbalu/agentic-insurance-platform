package io.github.ynvbalu.claims.agents;

import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.Content;
import dev.langchain4j.data.message.ImageContent;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.request.ChatRequestParameters;
import dev.langchain4j.model.chat.response.ChatResponse;

import java.net.URI;

/** LangChain4j Mistral 1.23.0 labels raw base64 as JPEG. Send a typed data URI instead. */
record MistralImages(ChatModel delegate) implements ChatModel {
    @Override
    public ChatRequestParameters defaultRequestParameters() {
        return delegate.defaultRequestParameters();
    }

    @Override
    public ChatResponse chat(ChatRequest request) {
        var messages = request.messages().stream().map(MistralImages::encode).toList();
        // Keep tools and response format. Per-turn ADK sampling overrides would
        // otherwise supersede the pinned Mistral client settings.
        var parameters = ChatRequestParameters.builder().overrideWith(request.parameters())
                .modelName(null).temperature(null).topP(null).topK(null).maxOutputTokens(null).build();
        var response = delegate.chat(request.toBuilder().messages(messages).parameters(parameters).build());
        // ADK otherwise invents an ID for a missing provider ID.
        for (var call : response.aiMessage().toolExecutionRequests()) {
            if (call.id() == null || call.id().isBlank()) {
                throw new IllegalArgumentException("Missing Mistral tool call ID");
            }
        }
        return response;
    }

    private static ChatMessage encode(ChatMessage message) {
        if (!(message instanceof UserMessage user)) {
            return message;
        }
        var parts = user.contents().stream().map(MistralImages::encode).toList();
        return user.toBuilder().contents(parts).build();
    }

    private static Content encode(Content content) {
        if (!(content instanceof ImageContent photo)) {
            return content;
        }
        var image = photo.image();
        if (image.base64Data() == null) {
            throw new IllegalArgumentException("Expected inline image bytes");
        }
        return ImageContent.from(URI.create("data:" + image.mimeType() + ";base64," + image.base64Data()));
    }
}
