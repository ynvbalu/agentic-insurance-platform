package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import tools.jackson.databind.ObjectMapper;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;

import static org.junit.jupiter.api.Assertions.*;

class PortalCheckpointTest {
    private static final ObjectMapper JSON = new ObjectMapper();
    private final UUID session = UUID.randomUUID();
    private final Key client = new Key("client_sessions", session.toString());
    private final Key checkpoint = new Key("java_sessions", session.toString());

    private RuntimeController.Message send(ClaimStorage storage, UUID request, String text, int count) {
        var turns = new RuntimeApplication().turns(storage, true);
        var controller = new RuntimeController(turns, "s3://local-demo/photos/");
        var images = new ArrayList<List<String>>();
        for (int i = 0; i < count; i++) {
            images.add(List.of("s3://local-demo/photos/" + session + "/" + i + ".webp", "image/webp"));
        }
        var body = JSON.valueToTree(Map.of("user_id", "alice", "session_id", session.toString(),
                "turn_id", request.toString(), "text", text, "images", images));
        var response = controller.invoke(body, session.toString());
        assertEquals(200, response.getStatusCode().value());
        return assertInstanceOf(RuntimeController.Message.class, response.getBody());
    }

    @Test
    void restartWithPartialIntakeThenReplayWithoutRepublishing(@TempDir Path root) throws Exception {
        var turn = UUID.randomUUID();
        String rest = "Front impact with suspension noise. Not drivable, no injuries, no other party, no police report.";
        try (var storage = ClaimStorage.open(root)) {
            storage.documents().atomic(tx -> {
                tx.put(client, """
                        {"backend":"local","user_id":"alice","transcript":[],"photo_count":0,"claim_id":null,"outcome":null}
                        """);
                tx.put(new Key("policies", "POL-DEMO"), """
                        {"policyholder_id":"CUST-A","policyholder_name":"Test Driver","vin":"DEMO-1",
                         "listed_drivers":["Test Driver"],"exclusions":[],"created_at":"2026-01-01T00:00:00Z",
                         "coverage":{"collision":true,"comprehensive":false,"deductible":500,"limits":5000},
                         "effective_date":"2026-01-01","expiration_date":"2026-12-31"}
                        """);
                return null;
            });
            assertNull(send(storage, session, "I want to file a claim", 0).claim_id());
            String first = "POL-DEMO VIN DEMO-1 collision on 2026-09-03. Test Driver at Junction.";
            assertNull(send(storage, UUID.randomUUID(), first, 0).claim_id());
            for (int i = 0; i < 3; i++) {
                var photo = Path.of("../../Insurance_Claims/data/seed/photos/CLM-93776584/" + i + ".webp");
                storage.photos().save(session.toString(), "" + i, Files.readAllBytes(photo), "image/webp");
            }
        }
        try (var storage = ClaimStorage.open(root)) {
            var result = send(storage, turn, rest, 3);
            assertEquals(Map.of("status", "pending_review"), result.outcome());
            assertEquals(result, send(storage, turn, rest, 3));
            var doc = storage.documents().read(checkpoint).orElseThrow();
            var snapshot = SessionFiles.decode(doc.json());
            assertEquals(3, doc.revision());
            assertEquals(result.outcome(), snapshot.events().getLast().outcome());
            assertEquals(3, snapshot.receipts().get(turn).completed().handoffs().size());
            var browser = storage.documents().read(client).orElseThrow().fields();
            assertEquals(result.claim_id(), browser.required("claim_id").asText());
            assertEquals(5, browser.required("transcript").size());
            assertEquals(3, browser.required("photo_count").asInt());
            assertFalse(browser.toString().contains("radiator"));
        }
    }
}
