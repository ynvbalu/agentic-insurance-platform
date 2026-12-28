package io.github.ynvbalu.claims.agents;

import com.google.adk.models.LlmRequest;
import com.google.genai.types.Content;
import com.google.genai.types.Part;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.Set;
import java.util.function.Function;

/** Resolve authorized references on an outgoing copy, never on session history. */
final class PhotoRequest {
    private static final Set<String> TYPES = Set.of("image/jpeg", "image/png", "image/webp", "image/heic");

    private PhotoRequest() {}

    static LlmRequest prepare(LlmRequest request, Function<String, byte[]> load) {
        // ADK can prepend uploads before replaying the original turns. Keep the last occurrence.
        var seen = new HashSet<String>();
        var turns = new ArrayList<Content>();
        for (var turn : request.contents().reversed()) {
            var parts = new ArrayList<Part>();
            for (var part : turn.parts().orElseThrow().reversed()) {
                if (part.inlineData().isPresent()) {
                    throw new IllegalArgumentException("Session photos must use references");
                }
                if (part.fileData().isPresent()) {
                    var file = part.fileData().orElseThrow();
                    String ref = file.fileUri().orElse("");
                    if (ref.isBlank() || !TYPES.contains(file.mimeType().orElse(""))) {
                        throw new IllegalArgumentException("Invalid photo reference or type");
                    }
                    if (!seen.add(ref)) {
                        continue;
                    }
                }
                parts.add(part);
            }
            if (!parts.isEmpty()) {
                turns.add(turn.toBuilder().parts(parts.reversed()).build());
            }
        }
        var outgoing = turns.reversed().stream().map(turn -> turn.toBuilder()
                .parts(turn.parts().orElseThrow().stream().map(part -> inline(part, load)).toList())
                .build()).toList();
        return request.toBuilder().contents(outgoing).build();
    }

    private static Part inline(Part part, Function<String, byte[]> load) {
        if (part.fileData().isEmpty()) {
            return part;
        }
        var file = part.fileData().orElseThrow();
        byte[] bytes = load.apply(file.fileUri().orElseThrow());
        if (bytes == null || bytes.length == 0) {
            throw new IllegalArgumentException("Photo unavailable");
        }
        return Part.fromBytes(bytes, file.mimeType().orElseThrow());
    }
}
