package io.github.ynvbalu.claims.core.storage;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

final class Documents {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .configure(com.fasterxml.jackson.databind.cfg.JsonNodeFeature.STRIP_TRAILING_BIGDECIMAL_ZEROES, false)
            .enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);

    private Documents() {}

    static ObjectNode parse(String json) {
        try {
            if (JSON.readTree(json) instanceof ObjectNode object) return object;
        } catch (JsonProcessingException ignored) {
            // Parsing errors can contain claim details.
        }
        throw new IllegalArgumentException("Expected a JSON document");
    }

    static ObjectNode empty() {
        return JSON.createObjectNode();
    }

    static JsonNode value(Object input) {
        return JSON.valueToTree(input);
    }

    static void merge(ObjectNode current, ObjectNode patch) {
        patch.properties().forEach(entry -> {
            String field = entry.getKey();
            if (entry.getValue() instanceof ObjectNode nested && current.get(field) instanceof ObjectNode child) {
                merge(child, nested);
            } else {
                current.set(field, entry.getValue());
            }
        });
    }
}
