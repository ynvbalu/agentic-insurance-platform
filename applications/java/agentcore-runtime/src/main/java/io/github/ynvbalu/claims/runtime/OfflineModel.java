package io.github.ynvbalu.claims.runtime;

import com.google.adk.models.BaseLlm;
import com.google.adk.models.BaseLlmConnection;
import com.google.adk.models.LlmRequest;
import com.google.adk.models.LlmResponse;
import com.google.genai.types.Content;
import com.google.genai.types.Part;
import io.reactivex.rxjava3.core.Flowable;

import java.util.regex.Pattern;

/** Explicitly scripted responses for the documented three-photo offline acceptance exercise only. */
final class OfflineModel extends BaseLlm {
    OfflineModel() {
        super("offline-three-photo-fixture");
    }

    @Override
    public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
        var parts = request.contents().getFirst().parts().orElseThrow();
        String prompt = parts.getFirst().text().orElseThrow();
        String reply;
        if (prompt.startsWith("Intake:")) {
            var date = Pattern.compile("\\b\\d{4}-\\d{2}-\\d{2}\\b").matcher(prompt);
            reply = date.find() && prompt.contains("Test Driver") && prompt.contains("Junction")
                    && prompt.contains("Front impact with suspension noise.")
                    && prompt.contains("Not drivable, no injuries, no other party, no police report") ? """
                    {"incident_date":"%s","incident_time":"","location":"Junction",
                     "description":"Front impact with suspension noise.","driver_name":"Test Driver",
                     "is_drivable":false,"anyone_injured":false,"other_party_involved":false,
                     "other_party_info":"","police_report_filed":false}
                    """.formatted(date.group()) : "{}";
        } else if (parts.size() > 1) {
            if (parts.stream().filter(part -> part.inlineData().isPresent()).count() != 3) {
                throw new IllegalStateException("The offline fixture expects exactly three photos");
            }
            reply = """
                    {"photo_descriptions":["Hood dent and broken headlight","Crushed front bumper","Bent fender"],
                     "consistency_score":0.9,"consistency_note":"Scripted three-photo fixture",
                     "photo_parts":["hood","headlight","front_bumper","fender"],"reported_parts":["suspension"],
                     "inferred_parts":["radiator"],"cause_covered":true,"coverage_confidence":0.9,
                     "coverage_reasoning":"Collision in the synthetic example."}
                    """;
        } else {
            reply = prompt.startsWith("Escalation:") ? "Visible front damage and reported suspension noise."
                    : "Your claim was received.";
        }
        return Flowable.just(LlmResponse.builder().content(Content.fromParts(Part.fromText(reply))).build());
    }

    @Override
    public BaseLlmConnection connect(LlmRequest request) {
        throw new UnsupportedOperationException();
    }
}
