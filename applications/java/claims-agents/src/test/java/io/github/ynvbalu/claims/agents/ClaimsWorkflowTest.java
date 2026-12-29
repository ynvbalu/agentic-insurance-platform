package io.github.ynvbalu.claims.agents;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.google.adk.models.BaseLlm;
import com.google.adk.models.BaseLlmConnection;
import com.google.adk.models.LlmRequest;
import com.google.adk.models.LlmResponse;
import com.google.genai.types.Content;
import com.google.genai.types.Part;
import io.reactivex.rxjava3.core.Flowable;
import org.junit.jupiter.api.Test;
import com.google.adk.workflow.NodeBody;
import io.opentelemetry.context.Context;
import io.opentelemetry.context.ContextKey;
import java.util.concurrent.Executors;

import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.junit.jupiter.api.Assertions.*;

class ClaimsWorkflowTest {
    @Test
    void restoresContextWhenAdkReusesAWorkerEvenAfterFailure() throws Exception {
        var key = ContextKey.<String>named("synthetic-turn");
        NodeBody<String, String> callback;
        try (var scope = Context.current().with(key, "first").makeCurrent()) {
            callback = ClaimsWorkflow.contextual((ctx, input) -> {
                if (input.isEmpty()) throw new IllegalStateException();
                return Context.current().get(key);
            });
        }
        try (var worker = Executors.newSingleThreadExecutor()) {
            assertEquals("first", worker.submit(() -> callback.apply(null, "sample")).get());
            worker.submit(() -> assertThrows(IllegalStateException.class,
                    () -> callback.apply(null, ""))).get();
            assertNull(worker.submit(() -> Context.current().get(key)).get());
        }
    }

    static final ClaimsWorkflow.Claim CLAIM = new ClaimsWorkflow.Claim("CLM-A1234567", "POL-A1234567",
            "collision", "Front impact with suspension noise.", SamplePhotos.REFS);

    static Optional<PolicyTools.Policy> lookup(String number) {
        return CLAIM.policyNumber().equals(number)
                ? Optional.of(new PolicyTools.Policy(true, Set.of("collision"), 5000)) : Optional.empty();
    }

    static void verifyChain(ClaimsWorkflow.Completed result) {
        assertEquals(List.of("intake", "assessment", "escalation"),
                result.handoffs().stream().map(ClaimsWorkflow.Handoff::from).toList());
        for (var edge : result.handoffs()) {
            assertEquals(new ClaimsWorkflow.ClaimContext(CLAIM, true, 5000), edge.context());
            assertFalse(edge.previousAgentResult().isBlank());
        }
        assertFalse(result.reply().isBlank());
    }

    private final List<LlmRequest> requests = new CopyOnWriteArrayList<>();
    private final ClaimsWorkflow workflow = new ClaimsWorkflow(stub("text"), stub("vision"), ClaimsWorkflowTest::lookup);
    private int emptyAt;

    private BaseLlm stub(String name) {
        return new BaseLlm(name) {
            @Override
            public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
                requests.add(request);
                String answer = requests.size() == emptyAt ? " " : "answer-" + requests.size();
                return Flowable.just(LlmResponse.builder().content(Content.fromParts(Part.fromText(answer))).build());
            }

            @Override
            public BaseLlmConnection connect(LlmRequest request) {
                throw new UnsupportedOperationException();
            }
        };
    }

    @Test
    void deliversEveryOutputToTheNextRole() throws Exception {
        var result = assertInstanceOf(ClaimsWorkflow.Completed.class, workflow.run(CLAIM));
        verifyChain(result);
        assertEquals("answer-4", result.reply());
        assertEquals(4, requests.size());
        for (int i = 0; i < requests.size(); i++) {
            var request = requests.get(i);
            assertEquals(i == 1 ? "vision" : "text", request.model().orElseThrow());
            var parts = request.contents().getFirst().parts().orElseThrow();
            assertEquals(i == 1 ? 4 : 1, parts.size());
            if (i > 0) {
                String data = parts.getFirst().text().orElseThrow().split("\n", 2)[1];
                var input = new ObjectMapper().readValue(data, ClaimsWorkflow.Handoff.class);
                assertEquals(result.handoffs().get(i - 1), input);
                assertEquals("answer-" + i, input.previousAgentResult());
            }
        }
    }

    @Test
    void waitsForMissingInformation() {
        var partial = new ClaimsWorkflow.Claim(CLAIM.claimId(), CLAIM.policyNumber(), "collision", " ", CLAIM.evidence());
        assertEquals(new ClaimsWorkflow.Waiting("claim_details"), workflow.run(partial));
        assertTrue(requests.isEmpty());
    }

    @Test
    void waitsForUnknownPolicy() {
        var unknown = new ClaimsWorkflow.Claim(CLAIM.claimId(), "unknown", "collision", "Impact", CLAIM.evidence());
        assertEquals(new ClaimsWorkflow.Waiting("policy_details"), workflow.run(unknown));
        assertTrue(requests.isEmpty());
    }

    @Test
    void stopsIfAssessmentReturnsNoResult() {
        emptyAt = 2;
        assertThrows(RuntimeException.class, () -> workflow.run(CLAIM));
        assertEquals(2, requests.size());
    }

    @Test
    void resumesTheOriginalInvocation() throws Exception {
        var partial = new ClaimsWorkflow.Claim(CLAIM.claimId(), CLAIM.policyNumber(), "collision", null, CLAIM.evidence());
        var first = workflow.turn("owner", "session", partial, null, null);
        var waiting = assertInstanceOf(ClaimsWorkflow.Waiting.class, first.result());
        assertThrows(SecurityException.class, () ->
                workflow.turn("other", "session", CLAIM, first.sessionJson(), waiting));
        var next = workflow.turn("owner", "session", CLAIM, first.sessionJson(), waiting);
        verifyChain(assertInstanceOf(ClaimsWorkflow.Completed.class, next.result()));
        var invocation = com.google.adk.sessions.Session.fromJson(first.sessionJson()).events().getFirst().invocationId();
        assertFalse(invocation.isBlank());
        assertTrue(com.google.adk.sessions.Session.fromJson(next.sessionJson()).events().stream()
                .allMatch(event -> invocation.equals(event.invocationId())));
    }

    @Test
    void acceptsSuccessiveCorrectionsWithoutLosingTheLatestAnswer() {
        var start = new ClaimsWorkflow.Claim(CLAIM.claimId(), "unknown", null, null, CLAIM.evidence());
        var partial = new ClaimsWorkflow.Claim(CLAIM.claimId(), "unknown", "collision", null, CLAIM.evidence());
        var wrong = new ClaimsWorkflow.Claim(CLAIM.claimId(), "unknown", "collision", CLAIM.description(), CLAIM.evidence());
        var first = workflow.turn("owner", "session", start, null, null);
        var second = workflow.turn("owner", "session", partial, first.sessionJson(),
                assertInstanceOf(ClaimsWorkflow.Waiting.class, first.result()));
        assertEquals(new ClaimsWorkflow.Waiting("claim_details"), second.result());
        var third = workflow.turn("owner", "session", wrong, second.sessionJson(),
                assertInstanceOf(ClaimsWorkflow.Waiting.class, second.result()));
        assertEquals(new ClaimsWorkflow.Waiting("policy_details"), third.result());
        assertTrue(requests.isEmpty());
        var last = workflow.turn("owner", "session", CLAIM, third.sessionJson(),
                assertInstanceOf(ClaimsWorkflow.Waiting.class, third.result()));
        verifyChain(assertInstanceOf(ClaimsWorkflow.Completed.class, last.result()));
        assertEquals(4, requests.size());
    }
}
