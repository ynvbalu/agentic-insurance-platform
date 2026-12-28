package io.github.ynvbalu.claims.core;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.UUID;
import java.util.function.Supplier;

/** Explicit turn correlation crosses ADK worker threads. Never log request bodies,
 * model output, credentials, exception messages or raw storage identifiers. */
public final class ClaimTrace {
    private static final Logger LOG = LoggerFactory.getLogger("claims.workflow");
    // Only controlled codes, never user-supplied text, are allowed in reason_code.
    public enum Reason {
        INVALID_REQUEST, INVALID_REQUEST_ID, REQUEST_CONFLICT, SESSION_NOT_FOUND, SIGN_IN_REQUIRED,
        ORIGIN_REJECTED, ROLE_REJECTED, INVALID_METHOD, MESSAGE_TOO_LONG, CLAIM_ALREADY_SUBMITTED,
        INVALID_PHOTO, UNSUPPORTED_PHOTO, PHOTO_TOO_LARGE, TOO_MANY_PHOTOS, PHOTO_NOT_FOUND,
        INVALID_POLICY, INVALID_POLICY_DATES, INVALID_COVERAGE, INVALID_VIN, POLICY_ALREADY_EXISTS,
        INVALID_MONEY, CLAIM_NOT_FOUND, DECISION_ALREADY_RECORDED, INVALID_DECISION,
        APPROVAL_AMOUNT_REQUIRED, NEGATIVE_APPROVAL_AMOUNT, APPROVAL_EXCEEDS_POLICY_LIMIT,
        CLAIM_DETAILS_REQUIRED, POLICY_DETAILS_REQUIRED, MODEL_BUSY, RUNTIME_UNAVAILABLE,
        SESSION_MISMATCH, INVALID_EVIDENCE
    }

    public static void rejected(String stage, int status, Reason reason) {
        LOG.atWarn().addKeyValue("turn_id", UUID.randomUUID().toString())
                .addKeyValue("stage", stage).addKeyValue("result", "rejected")
                .addKeyValue("http_status", status).addKeyValue("reason_code", reason.name())
                .log("claims.rejected");
    }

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
        finish(stage, result, start, failure, null, 0);
    }

    public void finish(String stage, String result, long start, Throwable failure, Reason reason, int status) {
        var event = failure == null ? LOG.atInfo() : LOG.atWarn();
        event.addKeyValue("turn_id", turn.toString()).addKeyValue("stage", stage)
                .addKeyValue("result", result)
                .addKeyValue("duration_ms", (System.nanoTime() - start) / 1_000_000);
        if (reason != null) event.addKeyValue("reason_code", reason.name());
        if (status > 0) event.addKeyValue("http_status", status);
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
