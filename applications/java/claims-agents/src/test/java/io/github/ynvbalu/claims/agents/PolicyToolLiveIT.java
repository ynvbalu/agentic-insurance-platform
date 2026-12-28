package io.github.ynvbalu.claims.agents;

import com.google.adk.models.BaseLlm;
import com.google.genai.types.Part;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

import java.io.IOException;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

@EnabledIfEnvironmentVariable(named = "CLAIMS_MISTRAL_TOOLS_LIVE", matches = "true")
class PolicyToolLiveIT {
    @Test
    void textTools() {
        exercise(MistralModel.create(System.getenv("MISTRAL_API_KEY")), List.of());
    }

    @Test
    void visionTools() throws IOException {
        var photos = SamplePhotos.read();
        var model = MistralModel.withPhotos(System.getenv("MISTRAL_API_KEY"), photos::get);
        exercise(model, List.of(SamplePhotos.photo(0), SamplePhotos.photo(1), SamplePhotos.photo(2)));
    }

    private void exercise(BaseLlm model, List<Part> photos) {
        var reads = new AtomicInteger();
        var turn = new PolicyToolTurn(model, number -> {
            reads.incrementAndGet();
            // Only the tool result supplies this distinctive synthetic amount.
            return Optional.of(new PolicyTools.Policy(true, Set.of("collision"), 4873));
        });
        var result = turn.run("POL-A1234567", "collision", photos);
        assertEquals(1, reads.get());
        assertEquals(2, Set.copyOf(result.callIds()).size());
        String reply = result.reply().toLowerCase(Locale.ROOT).replace(",", "");
        assertTrue(reply.contains("4873"), "Missing tool-supplied limit");
        assertTrue(reply.matches("(?s).*\\bcovered\\b.*") && !reply.contains("not covered"),
                "Unexpected coverage answer");
        if (!photos.isEmpty()) {
            assertTrue(reply.contains("hood") || reply.contains("bonnet"), "Missing visible panel");
        }
    }
}
