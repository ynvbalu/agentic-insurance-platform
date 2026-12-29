package io.github.ynvbalu.claims.evals;

import org.junit.jupiter.api.function.Executable;

import java.net.SocketTimeoutException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;

/** Exercise the real read-only worker against a portal store with no network access. */
public final class StalledWorker {
    private StalledWorker() {}

    public static void verify(Path directory, Executable submit, Executable retry) throws Throwable {
        var entered = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        var events = new ArrayList<String>();
        var source = new CompletedSubmissions(directory.resolve("claims-java.sqlite3"));
        var judge = MistralJudge.live(Map.of("CLAIMS_MISTRAL_JUDGE_ENABLED", "true", "MISTRAL_API_KEY", "fixture"),
                uri -> {
                    entered.countDown();
                    try {
                        assertTrue(release.await(20, TimeUnit.SECONDS), "Portal waited on the judge");
                    } catch (InterruptedException stopped) {
                        Thread.currentThread().interrupt();
                    }
                    throw new SocketTimeoutException();
                }, true);
        var worker = new OnlineEvaluations(source, Files.createDirectory(directory.resolve("receipts")),
                new OnlineEvaluations.Limits(100, 1), judge,
                new LangfuseScores(bytes -> fail("No upload on timeout")), events::add);
        submit.execute();
        var pending = source.after(0);
        assertEquals(1, pending.size(), "Expected the portal's submission link");
        assertNull(pending.getFirst().skip(), "The actual portal must produce an eligible record");
        try (var pool = Executors.newSingleThreadExecutor()) {
            var task = pool.submit(() -> { worker.poll(); return null; });
            try {
                assertTrue(entered.await(5, TimeUnit.SECONDS));
                retry.execute();
                assertFalse(task.isDone());
            } finally {
                release.countDown();
            }
            task.get(5, TimeUnit.SECONDS);
        }
        worker.poll();
        assertEquals(List.of("JUDGE_TIMEOUT"), events);
        assertEquals(1, source.after(0).size());
    }
}
