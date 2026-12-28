package io.github.ynvbalu.claims.core;

import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.SqliteStore;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.IOException;
import java.math.BigDecimal;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.*;
import java.util.function.Function;

import static io.github.ynvbalu.claims.core.ClaimRules.*;
import static io.github.ynvbalu.claims.core.storage.DocumentStore.*;
import static org.junit.jupiter.api.Assertions.*;

class ClaimServiceTest {
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-09-05T12:00:00Z"), ZoneOffset.UTC);
    private static final Key POLICY = new Key("policies", "POL-DEMO");
    private static final Key HOLDER = new Key("claim_history", "CUST-A");
    private static final Key BINDING = new Key("policy_owners", POLICY.id());
    private static final Key PACKAGE = new Key("escalations", "CLM-A");
    private static final Key LOG = new Key("claims_log", PACKAGE.id());
    private static final List<String> MESSAGES = List.of("VIN demo-1", "Hood dent");
    private static final RepairRules.Parts PARTS = new RepairRules.Parts(List.of("hood"), List.of("engine"));
    private SqliteStore store;
    private ClaimService service;
    private Policy policy;

    @BeforeEach
    void setup(@TempDir Path directory) throws IOException {
        store = new SqliteStore(directory);
        store.atomic(tx -> {
            tx.put(POLICY, """
                    {"policyholder_id":"CUST-A","policyholder_name":"Test Driver","vin":"DEMO-1",
                     "listed_drivers":["Test Driver"],"exclusions":[],"created_at":"2026-01-01T00:00:00Z",
                     "coverage":{"collision":true,"comprehensive":false,"deductible":100,"limits":5000},
                     "effective_date":"2026-01-01","expiration_date":"2026-12-31"}
                    """);
            tx.put(new Key("parts_pricing", "hood"), """
                    {"part_cost":100,"labor_hours":1}
                    """);
            return null;
        });
        service = new ClaimService(store, CLOCK);
        policy = service.identify("alice", POLICY.id(), MESSAGES).orElseThrow();
    }

    private Claim claim(String type, String vin) {
        return new Claim(PACKAGE.id(), policy, new Incident("2026-09-03", "12:00", "Demo", "Impact",
                "Test Driver", true, false, false, "", false),
                new Evidence(List.of("Hood dent", "Side view"), "Hood dent", BigDecimal.ONE,
                        "", vin, List.of("a", "b")), new Cause(type, true, BigDecimal.ONE, "Test"));
    }

    @Test
    void rechecksBindingAndPolicyInsideSubmission() {
        assertTrue(service.identify("alice", POLICY.id(), List.of("DEMO-10")).isEmpty());
        store.atomic(tx -> {
            tx.put(BINDING, "{\"subject\":\"bob\"}");
            tx.merge(POLICY, "{\"coverage\":{\"limits\":2500}}");
            return null;
        });
        assertTrue(service.identify("alice", POLICY.id(), MESSAGES).isEmpty());
        assertTrue(service.identify("bob", POLICY.id(), List.of()).isPresent());
        var stale = claim("collision", "DEMO-1");
        for (String owner : List.of("alice", "bob")) {
            assertThrows(IllegalArgumentException.class, () -> service.submit(owner, stale, PARTS, MESSAGES));
        }
        assertTrue(store.read(PACKAGE).isEmpty());
    }

    @Test
    void duplicateIsReadOnlyAndPrivateToTheOriginalOwner() {
        var claim = claim("collision", "DEMO-1");
        var result = service.submit("alice", claim, PARTS, MESSAGES);
        assertTrue(result.autoApproved());
        assertEquals(result.approvedAmount(), service.customerOutcome("alice", "CLM-A").get("approved_amount"));
        assertEquals(List.of("hood"), result.assessment().costEstimate().pricedParts());
        assertEquals(result, service.submit("alice", claim, PARTS, MESSAGES));
        assertThrows(IllegalArgumentException.class, () -> service.submit("bob", claim, PARTS, MESSAGES));
        for (Key key : List.of(PACKAGE, LOG, HOLDER, new Key("vin_claims", "DEMO-1"))) {
            assertEquals(1, store.read(key).orElseThrow().revision());
        }
        assertEquals(1, store.read(HOLDER).orElseThrow().fields().required("claims").size());
        assertTrue(store.read(LOG).orElseThrow().fields().required("auto_approved").asBoolean());
    }

    @Test
    void usesTheSubmittedVehicleForRiskAndKeepsStoredVinOutOfTheSnapshot() {
        var submitted = new Key("vin_claims", "OTHER");
        store.atomic(tx -> {
            tx.put(submitted, "{\"claims\":[{\"policyholder_id\":\"CUST-B\"}]}");
            return null;
        });
        var result = service.submit("alice", claim("collision", "OTHER"), PARTS, MESSAGES);
        assertEquals("needs_review", result.assessment().coverageResult().status());
        assertEquals(List.of("vin_reuse"), result.assessment().riskResult().hardFraudSignals());
        var row = store.read(PACKAGE).orElseThrow().fields();
        assertFalse(row.required("policy").has("vin"));
        assertEquals("OTHER", row.required("evidence").required("vin").textValue());
        assertFalse(row.required("evidence").required("vin_match").booleanValue());
        assertEquals(2, store.read(submitted).orElseThrow().fields().required("claims").size());
    }

    @Test
    void logConflictRollsBackTheWholeSubmission() {
        store.atomic(tx -> {
            tx.put(LOG, "{}");
            return null;
        });
        assertThrows(Conflict.class, () -> service.submit("alice", claim("collision", "DEMO-1"), PARTS, MESSAGES));
        assertTrue(store.read(PACKAGE).isEmpty());
        assertTrue(store.read(HOLDER).isEmpty());
        assertTrue(store.list("vin_claims").isEmpty());
        assertEquals(1, store.read(LOG).orElseThrow().revision());
    }

    @Test
    void uncoveredSkipsAllAssessmentLookupsAndOnlyAppendsAdministrativeHistory() {
        var spy = new AssessmentSpy(store);
        var result = new ClaimService(spy, CLOCK).submit("alice", claim("comprehensive", "DEMO-1"), PARTS, MESSAGES);
        assertEquals("not_covered", result.assessment().coverageResult().status());
        assertNull(result.assessment().riskResult());
        assertNull(result.assessment().costEstimate());
        assertEquals(Set.of(BINDING, POLICY, PACKAGE), spy.reads);
        assertEquals(1, store.read(HOLDER).orElseThrow().fields().required("claims").size());
        assertTrue(store.read(LOG).isEmpty());
    }

    private static final class AssessmentSpy implements DocumentStore {
        private final DocumentStore delegate;
        private final Set<Key> reads = new HashSet<>();

        AssessmentSpy(DocumentStore delegate) { this.delegate = delegate; }
        public Optional<Document> read(Key key) { throw new AssertionError("Nontransactional read"); }
        public List<Document> list(String collection) { throw new AssertionError("Unscoped scan"); }

        public <T> T atomic(Function<Transaction, T> work) {
            return delegate.atomic(tx -> work.apply(new Transaction() {
                public Optional<Document> read(Key key) {
                    reads.add(key);
                    return tx.read(key);
                }

                public void put(Key key, String json) { tx.put(key, json); }

                public void appendUnique(Key key, String field, List<?> values) {
                    assertEquals(HOLDER, key);
                    tx.appendUnique(key, field, values);
                }
            }));
        }
    }
}
