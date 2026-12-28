package io.github.ynvbalu.claims.agents;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** Opt in explicitly. The normal Surefire suite never sends a live request. */
@EnabledIfEnvironmentVariable(named = "CLAIMS_MISTRAL_LIVE", matches = "true")
class MistralLiveIT {
    @Test
    void respondsToSyntheticPrompt() {
        var model = MistralModel.create(System.getenv("MISTRAL_API_KEY"));
        String response;
        try {
            response = MistralModelTest.ask(model);
        } catch (RuntimeException error) {
            // Avoid including HTTP headers or provider diagnostics in test reports.
            throw new AssertionError("Mistral text check failed: " + error.getClass().getSimpleName());
        }
        assertEquals("READY", response.strip());
    }
}
