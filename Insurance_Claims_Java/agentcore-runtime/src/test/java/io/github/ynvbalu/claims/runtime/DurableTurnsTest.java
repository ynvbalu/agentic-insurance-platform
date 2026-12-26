package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow.Completed;
import io.github.ynvbalu.claims.agents.ClaimsWorkflow.Waiting;
import io.github.ynvbalu.claims.agents.MistralModel;
import io.github.ynvbalu.claims.agents.PolicyTools;
import io.github.ynvbalu.claims.runtime.DurableTurns.Turn;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.security.MessageDigest;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;

class DurableTurnsTest {
    @Test
    void agentCoreUsesMediumDirectlyAndLocalTextRetainsFallback() {
        assertEquals("mistral-medium-latest", RuntimeApplication.textModel("stub-only", true).model());
        assertEquals("mistral-small-latest", RuntimeApplication.textModel("stub-only", false).model());
    }

    static final String OWNER = "synthetic";
    static final String CLAIM = "CLM-A1234567";
    static final List<String> REFS = List.of("evidence://sample/0", "evidence://sample/1", "evidence://sample/2");
    static final Turn FIRST = new Turn(new UUID(0, 1), 0, "POL-A1234567", "collision", null, REFS);
    static final Turn SECOND = new Turn(new UUID(0, 2), 1, null, null, "Front impact and suspension noise.", List.of());

    @TempDir Path directory;

    private DurableTurns local(AtomicInteger reads) throws IOException {
        return new DurableTurns(new SessionFiles(directory), new ClaimsWorkflow(null, null, number -> {
            reads.incrementAndGet();
            return Optional.empty();
        }));
    }

    @Test
    void authenticatesBeforeReplayAndRejectsChangedInput() throws Exception {
        var service = local(new AtomicInteger());
        UUID id = service.open(OWNER, CLAIM);
        var result = service.submit(OWNER, id, FIRST);
        assertEquals(new Waiting("claim_details"), result);
        assertThrows(SecurityException.class, () -> service.submit("other", id, FIRST));
        assertThrows(SecurityException.class, () -> service.submit(OWNER, UUID.randomUUID(), FIRST));
        var conflict = new Turn(FIRST.turnId(), 0, FIRST.policyNumber(), "collision", "changed", REFS);
        assertThrows(IllegalStateException.class, () -> service.submit(OWNER, id, conflict));
        assertEquals(result, service.submit(OWNER, id, FIRST));
        assertThrows(IllegalArgumentException.class, () ->
                new Turn(UUID.randomUUID(), 1, null, null, null, List.of("data:image/webp;base64,x")));
    }

    @Test
    void rejectsReplacedOrIncompatibleCheckpoint() throws Exception {
        var service = local(new AtomicInteger());
        UUID id = service.open(OWNER, CLAIM);
        UUID other = service.open(OWNER, "CLM-B1234567");
        var file = directory.resolve(id + ".json");
        String original = Files.readString(file);
        Files.writeString(file, Files.readString(directory.resolve(other + ".json")));
        assertThrows(SecurityException.class, () -> service.submit(OWNER, id, FIRST));
        Files.writeString(file, original.replace("\"format\":2", "\"format\":1"));
        assertThrows(IllegalStateException.class, () -> service.submit(OWNER, id, FIRST));
        Files.writeString(file, "{");
        assertThrows(IOException.class, () -> service.submit(OWNER, id, FIRST));
    }

    @Test
    void concurrentRetriesCommitOnceAndStaleWritesFail() throws Exception {
        var reads = new AtomicInteger();
        var service = local(reads);
        UUID id = service.open(OWNER, CLAIM);
        service.submit(OWNER, id, FIRST);
        var barrier = new CyclicBarrier(2);
        try (var pool = Executors.newFixedThreadPool(2)) {
            Callable<ClaimsWorkflow.Result> task = () -> {
                var worker = local(reads);
                barrier.await(10, TimeUnit.SECONDS);
                return worker.submit(OWNER, id, SECOND);
            };
            var a = pool.submit(task);
            var b = pool.submit(task);
            assertEquals(new Waiting("policy_details"), a.get(20, TimeUnit.SECONDS));
            assertEquals(a.get(), b.get());
        }
        assertEquals(1, reads.get());
        var stale = new Turn(UUID.randomUUID(), 1, "changed", null, null, List.of());
        assertThrows(IllegalStateException.class, () -> service.submit(OWNER, id, stale));
        var corrected = new Turn(UUID.randomUUID(), 2, "replacement", null, null, List.of());
        assertEquals(new Waiting("policy_details"), service.submit(OWNER, id, corrected));
        assertEquals(2, reads.get());
    }

    @Test
    void competingWritesCannotBothAdvanceOneRevision() throws Exception {
        var service = local(new AtomicInteger());
        UUID id = service.open(OWNER, CLAIM);
        var barrier = new CyclicBarrier(2);
        try (var pool = Executors.newFixedThreadPool(2)) {
            Callable<Boolean> task = () -> {
                var turn = new Turn(UUID.randomUUID(), 0, null, null, "Impact", List.of());
                barrier.await(10, TimeUnit.SECONDS);
                try {
                    service.submit(OWNER, id, turn);
                    return true;
                } catch (IllegalStateException conflict) {
                    assertEquals("Stale revision", conflict.getMessage());
                    return false;
                }
            };
            var a = pool.submit(task);
            var b = pool.submit(task);
            assertNotEquals(a.get(20, TimeUnit.SECONDS), b.get(20, TimeUnit.SECONDS));
        }
    }

    @Test
    void failedTurnLeavesPriorCheckpointRecoverable() throws Exception {
        var service = local(new AtomicInteger());
        UUID id = service.open(OWNER, CLAIM);
        service.submit(OWNER, id, FIRST);
        var file = directory.resolve(id + ".json");
        byte[] before = Files.readAllBytes(file);
        var broken = new DurableTurns(new SessionFiles(directory), new ClaimsWorkflow(null, null, number -> {
            throw new IllegalStateException("Lookup unavailable");
        }));
        assertThrows(RuntimeException.class, () -> broken.submit(OWNER, id, SECOND));
        assertArrayEquals(before, Files.readAllBytes(file));
        assertEquals(new Waiting("policy_details"), service.submit(OWNER, id, SECOND));
    }

    @Test
    void restartOffline() throws Exception {
        restart(directory, false);
    }

    static void restart(Path directory, boolean live) throws Exception {
        for (var phase : List.of("start", "resume", "replay")) {
            var builder = new ProcessBuilder(Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                    "-cp", System.getProperty("surefire.test.class.path"), DurableTurnsTest.class.getName(),
                    directory.toString(), phase, Boolean.toString(live));
            boolean needsKey = live && phase.equals("resume");
            if (!needsKey) {
                builder.environment().remove("MISTRAL_API_KEY");
            }
            builder.redirectErrorStream(true).redirectOutput(live ? ProcessBuilder.Redirect.DISCARD : ProcessBuilder.Redirect.INHERIT);
            var process = builder.start();
            try {
                assertTrue(process.waitFor(needsKey ? 270 : 30, TimeUnit.SECONDS), phase);
                assertEquals(0, process.exitValue(), phase);
            } finally {
                process.destroyForcibly();
            }
        }
    }

    // Each phase runs in a new JVM. Only the private test directory survives.
    public static void main(String[] args) throws Exception {
        Path dir = Path.of(args[0]);
        String phase = args[1];
        boolean live = Boolean.parseBoolean(args[2]);
        boolean resume = phase.equals("resume");
        Path identity = dir.resolve("id");
        var photos = new LinkedHashMap<String, byte[]>();
        var resolved = new ArrayList<String>();
        if (resume && live) {
            Path sample = Path.of("../../Insurance_Claims/data/seed/photos/CLM-93776584");
            for (int i = 0; i < REFS.size(); i++) {
                photos.put(REFS.get(i), Files.readAllBytes(sample.resolve(i + ".webp")));
            }
        }
        String key = System.getenv("MISTRAL_API_KEY");
        var workflow = new ClaimsWorkflow(
                resume && live ? MistralModel.create(key) : null,
                resume && live ? MistralModel.withPhotos(key, ref -> {
                    resolved.add(ref);
                    return photos.get(ref);
                }) : null,
                number -> {
                    if (!resume || !FIRST.policyNumber().equals(number)) {
                        throw new IllegalStateException("Unexpected lookup");
                    }
                    return live ? Optional.of(new PolicyTools.Policy(true, Set.of("collision"), 5000))
                            : Optional.empty();
                });
        var turns = new DurableTurns(new SessionFiles(dir), workflow);
        var waiting = new Waiting("claim_details");
        if (phase.equals("start")) {
            UUID id = turns.open(OWNER, CLAIM);
            assertEquals(waiting, turns.submit(OWNER, id, FIRST));
            Files.writeString(identity, id.toString());
            return;
        }
        UUID id = UUID.fromString(Files.readString(identity));
        Path file = dir.resolve(id + ".json");
        byte[] before = Files.readAllBytes(file);
        var result = turns.submit(OWNER, id, SECOND);
        if (live) {
            var completed = assertInstanceOf(Completed.class, result);
            assertEquals(List.of("intake", "assessment", "escalation"),
                    completed.handoffs().stream().map(ClaimsWorkflow.Handoff::from).toList());
            for (var edge : completed.handoffs()) {
                assertEquals(new ClaimsWorkflow.Claim(CLAIM, FIRST.policyNumber(), FIRST.incidentType(),
                        SECOND.description(), REFS), edge.context().claim());
            }
            assertFalse(completed.reply().isBlank());
            if (resume) {
                assertEquals(REFS, resolved);
                String data = Files.readString(file);
                assertFalse(data.contains(key) || data.contains("data:image/"));
                for (var photo : photos.values()) {
                    assertFalse(data.contains(Base64.getEncoder().encodeToString(photo).substring(0, 64)));
                }
            }
            var extra = new Turn(UUID.randomUUID(), 2, null, null, "duplicate", List.of());
            assertThrows(IllegalStateException.class, () -> turns.submit(OWNER, id, extra));
        } else {
            assertEquals(new Waiting("policy_details"), result);
        }
        assertEquals(waiting, turns.submit(OWNER, id, FIRST));
        Path digest = dir.resolve("response.sha256");
        byte[] actual = MessageDigest.getInstance("SHA-256").digest(new ObjectMapper().writeValueAsBytes(result));
        if (resume) {
            Files.write(digest, actual);
        } else {
            assertArrayEquals(Files.readAllBytes(digest), actual);
            assertArrayEquals(before, Files.readAllBytes(file));
        }
    }
}
