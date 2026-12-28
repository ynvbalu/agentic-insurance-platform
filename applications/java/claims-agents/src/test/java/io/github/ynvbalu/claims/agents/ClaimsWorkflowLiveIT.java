package io.github.ynvbalu.claims.agents;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Locale;

import static io.github.ynvbalu.claims.agents.ClaimsWorkflowTest.*;
import static org.junit.jupiter.api.Assertions.*;

@EnabledIfEnvironmentVariable(named = "CLAIMS_MISTRAL_WORKFLOW_LIVE", matches = "true")
class ClaimsWorkflowLiveIT {
    @Test
    void fourRolesWithSampleEvidence() throws IOException {
        String key = System.getenv("MISTRAL_API_KEY");
        var photos = SamplePhotos.read();
        var resolved = new ArrayList<String>();
        var workflow = new ClaimsWorkflow(MistralModel.create(key), MistralModel.withPhotos(key, ref -> {
            resolved.add(ref);
            return photos.get(ref);
        }), ClaimsWorkflowTest::lookup);
        try {
            var partial = new ClaimsWorkflow.Claim(CLAIM.claimId(), CLAIM.policyNumber(),
                    CLAIM.incidentType(), CLAIM.description(), null);
            assertEquals(new ClaimsWorkflow.Waiting("claim_details"), workflow.run(partial));
            assertTrue(resolved.isEmpty());
            var result = assertInstanceOf(ClaimsWorkflow.Completed.class, workflow.run(CLAIM));
            verifyChain(result);
            assertEquals(SamplePhotos.REFS, resolved);
            String assessment = result.handoffs().get(1).previousAgentResult().toLowerCase(Locale.ROOT);
            assertTrue(assessment.contains("hood") || assessment.contains("bonnet"));
            assertTrue(result.reply().toLowerCase(Locale.ROOT).contains("review"));
        } catch (RuntimeException error) {
            throw new AssertionError("Workflow check failed: " + error.getClass().getSimpleName());
        }
    }
}
