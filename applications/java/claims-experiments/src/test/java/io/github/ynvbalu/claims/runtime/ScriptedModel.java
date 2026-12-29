package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.JsonNode;
import com.google.adk.models.BaseLlm;
import com.google.adk.models.BaseLlmConnection;
import com.google.adk.models.LlmRequest;
import com.google.adk.models.LlmResponse;
import com.google.genai.types.Content;
import com.google.genai.types.Part;
import io.reactivex.rxjava3.core.Flowable;

import java.util.ArrayList;
import java.util.List;

/** Only the two selected response bodies enter this adapter. No case ID, expected path or verdict. */
final class ScriptedModel extends BaseLlm {
    static final String VERSION = "golden-script-v1";
    private final JsonNode intake;
    private final JsonNode vision;
    private final List<String> calls = new ArrayList<>();
    private JsonNode extraction;

    ScriptedModel(JsonNode intake, JsonNode vision) {
        super(VERSION);
        this.intake = intake;
        this.vision = vision;
    }

    void resetTurn() {
        calls.clear();
        extraction = null;
    }

    List<String> calls() { return List.copyOf(calls); }
    JsonNode extraction() { return extraction; }

    @Override public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
        var parts = request.contents().getFirst().parts().orElseThrow();
        String prompt = parts.getFirst().text().orElseThrow();
        int photos = (int) parts.stream().filter(part -> part.inlineData().isPresent()).count();
        calls.add(photos == 0 ? "text" : "vision");
        String reply;
        if (photos > 0 && vision != null && photos == vision.required("photo_descriptions").size()) {
            reply = vision.toString();
        } else if (photos == 0 && prompt.startsWith("Intake:") && intake != null) {
            extraction = intake;
            reply = intake.toString();
        } else if (photos == 0 && prompt.startsWith("Escalation:")) {
            reply = "Review the recorded observations and reported symptoms separately.";
        } else if (photos == 0 && prompt.startsWith("Reply:")) {
            reply = "Your claim was received.";
        } else {
            throw new IllegalStateException("Unexpected model request");
        }
        return Flowable.just(LlmResponse.builder().content(Content.fromParts(Part.fromText(reply))).build());
    }

    @Override public BaseLlmConnection connect(LlmRequest request) {
        throw new UnsupportedOperationException();
    }
}
