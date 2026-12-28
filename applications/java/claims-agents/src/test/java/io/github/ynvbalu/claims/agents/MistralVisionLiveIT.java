package io.github.ynvbalu.claims.agents;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

import java.io.IOException;
import java.util.List;
import java.util.Locale;

import static org.junit.jupiter.api.Assertions.*;

@EnabledIfEnvironmentVariable(named = "CLAIMS_MISTRAL_VISION_LIVE", matches = "true")
class MistralVisionLiveIT {
    @Test
    void describesAllThreeSamplePhotos() throws IOException {
        var photos = SamplePhotos.read();
        var model = MistralModel.withPhotos(System.getenv("MISTRAL_API_KEY"), photos::get);
        assertEquals("mistral-medium-latest", model.model());
        String text;
        try {
            text = model.generateContent(SamplePhotos.request(), false)
                    .blockingSingle().content().orElseThrow().text();
        } catch (RuntimeException error) {
            throw new AssertionError("Mistral vision check failed: " + error.getClass().getSimpleName());
        }
        var lines = text.lines().map(String::strip).filter(line -> !line.isEmpty()).toList();
        assertEquals(4, lines.size());
        String panel = lines.getFirst().toUpperCase(Locale.ROOT);
        assertTrue(List.of("ROOF", "HOOD", "TRUNK", "DOOR", "UNKNOWN").contains(panel));
        System.out.println("Observation on the combined views: " + panel);
        // These visual anchors are specific to the fixtures and are absent from the prompt.
        var anchors = List.of("dark|black|navy", "stripe", "vest|green|yellow|reflective|high.vis");
        for (int i = 0; i < anchors.size(); i++) {
            String scene = lines.get(i + 1).toLowerCase(Locale.ROOT);
            assertTrue(scene.matches(".*(" + anchors.get(i) + ").*"), "Unverified scene " + (i + 1));
        }
        assertEquals("HOOD", panel);
    }
}
