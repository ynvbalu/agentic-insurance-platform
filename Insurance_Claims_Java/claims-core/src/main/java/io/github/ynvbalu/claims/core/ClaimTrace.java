package io.github.ynvbalu.claims.core;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.UUID;
import java.util.function.Supplier;

/** Explicit turn correlation crosses ADK worker threads. Never log request bodies,
 * model output, credentials, exception messages or raw storage identifiers. */
public final class ClaimTrace {
    private static final Logger LOG = LoggerFactory.getLogger("claims.workflow");
    private final UUID turn;

    public ClaimTrace(UUID turn) {
        this.turn = turn;
    }

    public <T> T step(String stage, Supplier<T> task) {
        long start = System.nanoTime();
        try {
            T result = task.get();
            finish(stage, "ok", start, null);
            return result;
        } catch (RuntimeException failure) {
            finish(stage, "failed", start, failure);
            throw failure;
        }
    }

    public void finish(String stage, String result, long start, Throwable failure) {
        var event = failure == null ? LOG.atInfo() : LOG.atWarn();
        event.addKeyValue("turn_id", turn.toString()).addKeyValue("stage", stage)
                .addKeyValue("result", result)
                .addKeyValue("duration_ms", (System.nanoTime() - start) / 1_000_000);
        if (failure != null) {
            event.addKeyValue("error_type", failure.getClass().getSimpleName());
            for (var frame : failure.getStackTrace()) {
                if (frame.getClassName().startsWith("io.github.ynvbalu.claims.")) {
                    event.addKeyValue("error_site", frame.getClassName() + "." + frame.getMethodName()
                            + ":" + frame.getLineNumber());
                    break;
                }
            }
        }
        event.log("claims.step");
    }

    public void photos(String stage, int count) {
        LOG.atInfo().addKeyValue("turn_id", turn.toString()).addKeyValue("stage", stage)
                .addKeyValue("photo_count", count).log("claims.received");
    }
}
