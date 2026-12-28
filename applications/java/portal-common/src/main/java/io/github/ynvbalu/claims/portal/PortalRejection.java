package io.github.ynvbalu.claims.portal;

import io.github.ynvbalu.claims.core.ClaimTrace;
import io.github.ynvbalu.claims.core.ClaimTrace.Reason;

/** Log a handled rejection once, either within a timed step or at the HTTP boundary. */
public abstract class PortalRejection extends RuntimeException {
    public final int status;
    private final Reason reason;
    private boolean recorded;

    protected PortalRejection(int status, Reason reason, String detail) {
        super(detail);
        this.status = status;
        this.reason = reason;
    }

    public static <T> T step(String stage, java.util.function.Supplier<T> action) {
        var trace = new ClaimTrace(java.util.UUID.randomUUID());
        long start = System.nanoTime();
        try {
            T value = action.get();
            trace.finish(stage, "ok", start, null);
            return value;
        } catch (PortalRejection rejection) {
            rejection.record(trace, stage, start);
            throw rejection;
        } catch (RuntimeException failure) {
            trace.finish(stage, "failed", start, failure);
            throw failure;
        }
    }

    public void record(String stage) {
        if (!recorded) ClaimTrace.rejected(stage, status, reason);
        recorded = true;
    }

    public void record(ClaimTrace trace, String stage, long start) {
        trace.finish(stage, "rejected", start, this, reason, status);
        recorded = true;
    }
}
