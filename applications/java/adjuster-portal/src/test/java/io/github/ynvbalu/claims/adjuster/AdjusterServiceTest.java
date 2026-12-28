package io.github.ynvbalu.claims.adjuster;

import io.github.ynvbalu.claims.core.ClaimRules;
import io.github.ynvbalu.claims.core.ClaimService;
import io.github.ynvbalu.claims.core.DecisionRules.Decision;
import io.github.ynvbalu.claims.core.RepairRules;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.core.storage.SqliteStore;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.math.BigDecimal;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;

import static org.junit.jupiter.api.Assertions.*;

class AdjusterServiceTest {
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-09-25T12:00:00Z"), ZoneOffset.UTC);
    private static final Key CLAIM = new Key("escalations", "CLM-1");
    private static final Key LOG = new Key("claims_log", CLAIM.id());
    private static final AdjusterService.PolicyInput FORM = new AdjusterService.PolicyInput(
            " Alex ", " test-vin ", List.of(" Alex "), true, true, BigDecimal.valueOf(500),
            BigDecimal.valueOf(5000), "2026-01-01", "2027-01-01", List.of("racing"));
    static final String PENDING = """
            {"claim_id":"CLM-1","status":"pending_review","policy_number":"POL-1",
             "policy":{"policyholder_name":"Alex","policyholder_id":"CUST-1","coverage":{"limits":5000}},
             "priority_result":{"priority":"medium"},"recommendation":{"recommended_action":"approve"},
             "queued_at":"2026-09-01T00:00:00Z"}
            """;
    private SqliteStore store;
    private AdjusterService commands;

    @BeforeEach
    void create(@TempDir Path dir) throws IOException {
        store = new SqliteStore(dir);
        commands = new AdjusterService(store, true, CLOCK, () -> new UUID(0, 1));
    }

    @Test
    void missingOwnerAndDuplicateNeverOverwrite() {
        assertEquals(400, assertThrows(AdjusterService.Problem.class, () -> commands.create(FORM)).status);
        assertTrue(store.list("policies").isEmpty());
        store.atomic(tx -> {
            tx.put(new Key("demo_identity", "customer"), "{\"subject\":\"demo\"}");
            return null;
        });
        String number = commands.create(FORM).required("policy_number").asText();
        var owner = new Key("policy_owners", number);
        assertEquals("demo", store.read(owner).orElseThrow().fields().required("subject").asText());
        assertEquals(409, assertThrows(AdjusterService.Problem.class, () -> commands.create(FORM)).status);
        assertEquals(1, store.read(owner).orElseThrow().revision());
        assertEquals(1, store.read(new Key("policies", number)).orElseThrow().revision());
    }

    @Test
    void approvalUsesTheSavedPolicyLimitAndKeepsTheFullClaim() {
        var local = new AdjusterService(store, false, CLOCK, UUID::randomUUID);
        String number = local.create(FORM).required("policy_number").asText();
        var service = new ClaimService(store, CLOCK);
        var messages = List.of("VIN test-vin. Hood bent.");
        var policy = service.identify("customer", number, messages).orElseThrow();
        var claim = new ClaimRules.Claim(CLAIM.id(), policy,
                new ClaimRules.Incident("2026-08-01", "", "Intersection", "Collision",
                        "Alex", true, false, false, "", false),
                new ClaimRules.Evidence(List.of("Hood bent", "Hood dent"), "Hood bent", BigDecimal.ONE,
                        "", "TEST-VIN", List.of("evidence://sample/1.jpg", "evidence://sample/2.jpg")),
                new ClaimRules.Cause("collision", true, BigDecimal.ONE, "Covered"));
        var parts = new RepairRules.Parts(List.of("hood"), List.of());
        assertEquals("pending_review", service.submit("customer", claim, parts, messages).status());
        assertEquals(400, assertThrows(AdjusterService.Problem.class, () -> local.decide(CLAIM.id(),
                new Decision("approve", new BigDecimal("5000.01"), ""))).status);
        assertTrue(store.read(LOG).isEmpty());
        var decision = new Decision("approve", new BigDecimal("1234.56"), "Synthetic review");
        assertEquals("approved:1234.56", local.decide(CLAIM.id(), decision).required("final_decision").asText());
        assertEquals(2, store.read(CLAIM).orElseThrow().fields().requiredAt("/evidence/photo_refs").size());
        assertEquals(409, assertThrows(AdjusterService.Problem.class, () -> local.decide(CLAIM.id(), decision)).status);
        assertEquals(1, store.read(LOG).orElseThrow().revision());
    }

    @Test
    void onlyOneConcurrentDecisionCommits() throws Exception {
        store.atomic(tx -> {
            tx.put(CLAIM, PENDING);
            return null;
        });
        var barrier = new CyclicBarrier(2);
        try (var pool = Executors.newFixedThreadPool(2)) {
            var outcomes = new ArrayList<Future<Integer>>();
            for (String action : List.of("approve", "deny")) {
                outcomes.add(pool.submit(() -> {
                    barrier.await(10, TimeUnit.SECONDS);
                    try {
                        commands.decide(CLAIM.id(), new Decision(action, BigDecimal.valueOf(1000), "Reviewed"));
                        return 200;
                    } catch (AdjusterService.Problem failure) {
                        return failure.status;
                    }
                }));
            }
            assertEquals(Set.of(200, 409), Set.of(outcomes.getFirst().get(), outcomes.getLast().get()));
        }
        assertEquals(1, store.read(LOG).orElseThrow().revision());
        var resolved = store.read(CLAIM).orElseThrow();
        assertEquals(2, resolved.revision());
        assertEquals("resolved", resolved.fields().required("status").asText());
        assertEquals(resolved.fields().required("resolved_at"), store.read(LOG).orElseThrow().fields().required("logged_at"));
    }
}
