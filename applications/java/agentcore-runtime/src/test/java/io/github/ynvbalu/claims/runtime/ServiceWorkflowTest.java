package io.github.ynvbalu.claims.runtime;

import com.google.adk.models.BaseLlm;
import com.google.adk.models.BaseLlmConnection;
import com.google.adk.models.LlmRequest;
import com.google.adk.models.LlmResponse;
import com.google.genai.types.Content;
import com.google.genai.types.Part;
import io.reactivex.rxjava3.core.Flowable;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.core.ClaimService;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.core.storage.LocalPhotoStore;
import io.github.ynvbalu.claims.core.storage.SqliteStore;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import io.opentelemetry.sdk.common.CompletableResultCode;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.*;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ServiceWorkflowTest {
    private static final Key PACKAGE = new Key("escalations", "CLM-X");
    private static final String REPORT = "VIN DEMO-1. Test Driver at Junction on 2026-09-03. "
            + "Front impact with suspension noise. Drivable, no injuries, no other party, no police report.";
    private static final String INCIDENT = """
            {"incident_date":"2026-09-03","incident_time":"","location":"Junction",
             "description":"Front impact with suspension noise.","driver_name":"Test Driver",
             "is_drivable":true,"anyone_injured":false,"other_party_involved":false,
             "other_party_info":"","police_report_filed":false}
            """;
    private static final String DAMAGE = """
            {"photo_descriptions":["Hood dent","Bent hood","Hood damage"],"consistency_score":0.9,
             "consistency_note":"","photo_parts":["hood"],"reported_parts":["suspension","engine"],
             "inferred_parts":["radiator"],"cause_covered":true,"coverage_confidence":0.9,
             "coverage_reasoning":"Collision."}
            """;
    private final List<String> refs = new ArrayList<>();
    private final List<LlmRequest> calls = new CopyOnWriteArrayList<>();
    private String incident = INCIDENT;
    private String damage = DAMAGE;
    private SqliteStore store;
    private ClaimsWorkflow workflow;

    @BeforeEach
    void setup(@TempDir Path directory) throws Exception {
        var photos = new LocalPhotoStore(directory);
        for (int i = 0; i < 3; i++) {
            Path path = Path.of("../../../shared/data/sample-photos/CLM-93776584", i + ".webp");
            photos.save("sample", "" + i, Files.readAllBytes(path), "image/webp");
            refs.add("evidence://sample/" + i + ".webp");
        }
        store = new SqliteStore(directory);
        store.atomic(tx -> {
            tx.put(new Key("policies", "POL-DEMO"), """
                    {"policyholder_id":"CUST-A","policyholder_name":"Test Driver","vin":"DEMO-1",
                     "listed_drivers":["Test Driver"],"exclusions":[],"created_at":"2026-01-01T00:00:00Z",
                     "coverage":{"collision":true,"comprehensive":false,"deductible":100,"limits":5000},
                     "effective_date":"2026-01-01","expiration_date":"2026-12-31"}
                    """);
            for (String name : List.of("hood", "suspension", "engine", "radiator")) {
                tx.put(new Key("parts_pricing", name), "{\"part_cost\":1200,\"labor_hours\":1}");
            }
            return null;
        });
        var model = new BaseLlm("offline") {
            @Override
            public Flowable<LlmResponse> generateContent(LlmRequest request, boolean stream) {
                calls.add(request);
                String prompt = request.contents().getFirst().parts().orElseThrow().getFirst().text().orElseThrow();
                String answer = prompt.startsWith("Intake:") ? incident : prompt.contains("photo_parts") ? damage
                        : "Untrusted summary claiming auto_approved";
                return Flowable.just(LlmResponse.builder().content(Content.fromParts(Part.fromText(answer))).build());
            }
            @Override
            public BaseLlmConnection connect(LlmRequest request) { throw new UnsupportedOperationException(); }
        };
        var clock = Clock.fixed(Instant.parse("2026-09-05T12:00:00Z"), ZoneOffset.UTC);
        workflow = ClaimsWorkflow.backedBy(model, model, new ClaimService(store, clock),
                ref -> RuntimeApplication.read(directory, ref));
    }

    private ClaimsWorkflow.Claim claim(String type) {
        return new ClaimsWorkflow.Claim("CLM-X", "POL-DEMO", type, REPORT, refs);
    }

    private ClaimsWorkflow.Result run(String type) {
        return workflow.turn("alice", "sample", claim(type), null, null).result();
    }

    @Test
    void acceptsNaturalVinAndRepeatedLabelButRejectsConflictingNumbers() {
        var natural = REPORT.replace("VIN DEMO-1", "My VIN is demo-1");
        var conflict = new ClaimsWorkflow.Claim("CLM-X", "POL-DEMO", "collision",
                natural + "\nVIN: OTHER-2", refs);
        assertInstanceOf(ClaimsWorkflow.Waiting.class,
                workflow.turn("alice", "sample", conflict, null, null).result());
        assertTrue(calls.isEmpty());
        var confirmed = new ClaimsWorkflow.Claim("CLM-X", "POL-DEMO", "collision",
                natural + "\nVIN: DEMO-1", refs);
        damage = DAMAGE.replace("[\"suspension\",\"engine\"]", "[\"hood\",\"suspension\"]");
        assertInstanceOf(ClaimsWorkflow.Completed.class,
                workflow.turn("alice", "sample", confirmed, null, null).result());
        assertTrue(store.read(PACKAGE).isPresent());
        for (var call : calls) assertFalse(call.toString().toUpperCase().contains("DEMO-1"));
    }

    @Test
    void exporterFailureCannotRepeatOrBlockClaim() throws Exception {
        var failed = new java.util.concurrent.CountDownLatch(1);
        var exporter = mock(SpanExporter.class);
        when(exporter.shutdown()).thenReturn(CompletableResultCode.ofSuccess());
        when(exporter.export(anyCollection())).thenAnswer(invocation -> {
            failed.countDown();
            return CompletableResultCode.ofFailure();
        });
        try (var sdk = ClaimsTelemetry.create(ClaimsTelemetry.Service.RUNTIME, exporter)) {
            sdk.check().close();
            assertTrue(failed.await(5, java.util.concurrent.TimeUnit.SECONDS));
            try (var scope = sdk.request(io.github.ynvbalu.claims.observability.Operation.RUNTIME)) {
                assertInstanceOf(ClaimsWorkflow.Completed.class, run("collision"));
            }
        }
        assertEquals(4, calls.size());
        assertTrue(store.read(PACKAGE).isPresent());
        assertEquals(Map.of("status", "pending_review"), workflow.customerOutcome("alice", "CLM-X"));
    }

    @Test
    void realGraphUsesOnlySupportedPartsAndScopedPhotos() {
        var completed = assertInstanceOf(ClaimsWorkflow.Completed.class, run("collision"));
        assertEquals(4, calls.size());
        assertEquals(3, calls.get(1).contents().getFirst().parts().orElseThrow().stream()
                .filter(p -> p.inlineData().isPresent()).count());
        for (var call : calls) {
            var text = call.contents().getFirst().parts().orElseThrow().getFirst().text().orElseThrow();
            assertFalse(text.contains("DEMO-1") || text.contains("POL-DEMO") || text.contains("evidence://"));
        }
        assertTrue(completed.handoffs().get(1).previousAgentResult().contains("radiator"));
        assertFalse(completed.handoffs().get(1).previousAgentResult().contains("engine"));
        var row = store.read(PACKAGE).orElseThrow().fields();
        var parts = row.requiredAt("/cost_estimate/part_provenance");
        assertEquals(2, parts.size());
        assertEquals("photo_confirmed", parts.requiredAt("/hood/provenance").asText());
        assertEquals("claimed_only", parts.requiredAt("/suspension/provenance").asText());
        assertFalse(row.required("policy").has("vin"));
        assertEquals(3, row.requiredAt("/evidence/photo_refs").size());
        assertThrows(SecurityException.class, () -> workflow.customerOutcome("bob", "CLM-X"));
    }

    @Test
    void uncoveredSkipsRiskAndPricingEvenWhenModelSuggestsCoverage() {
        var done = assertInstanceOf(ClaimsWorkflow.Completed.class, run("comprehensive"));
        assertFalse(done.handoffs().getFirst().context().covered());
        var row = store.read(PACKAGE).orElseThrow().fields();
        assertEquals("not_covered", row.requiredAt("/coverage_result/status").asText());
        assertTrue(row.required("risk_result").isNull());
        assertTrue(row.required("cost_estimate").isNull());
        assertEquals(Map.of("status", "pending_review"), workflow.customerOutcome("alice", "CLM-X"));
    }

    @Test
    void incompleteIntakeCanResumeWithAnActualPolicy() {
        incident = "{}";
        var turn = workflow.turn("alice", "sample", claim("collision"), null, null);
        var waiting = assertInstanceOf(ClaimsWorkflow.Waiting.class, turn.result());
        assertEquals(1, calls.size());
        assertTrue(store.read(PACKAGE).isEmpty());
        incident = INCIDENT;
        var next = workflow.turn("alice", "sample", claim("collision"), turn.sessionJson(), waiting);
        assertInstanceOf(ClaimsWorkflow.Completed.class, next.result());
        assertEquals(1, store.read(PACKAGE).orElseThrow().revision());
    }

    @Test
    void duplicateUploadsWaitAndForeignSessionIsRejectedBeforeModels() {
        refs.replaceAll(ref -> refs.getFirst());
        assertInstanceOf(ClaimsWorkflow.Waiting.class, run("collision"));
        refs.set(1, "evidence://foreign/1.webp");
        assertThrows(RuntimeException.class, () -> run("collision"));
        assertTrue(calls.isEmpty());
        assertTrue(store.read(PACKAGE).isEmpty());
    }

    @Test
    void unsupportedIncidentAndInvalidVisionCannotCreateClaim() {
        incident = INCIDENT.replace("Test Driver", "Invented Driver");
        assertThrows(RuntimeException.class, () -> run("collision"));
        incident = INCIDENT;
        damage = "{}";
        assertThrows(RuntimeException.class, () -> run("collision"));
        assertTrue(store.read(PACKAGE).isEmpty());
    }
}
