package io.github.ynvbalu.claims.portal;

import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.DocumentStore.Key;
import io.github.ynvbalu.claims.observability.ClaimSpan;

/** Local lookup only. Never attach a business identifier or extend a span across human wait time. */
public final class ReviewLinks {
    private ReviewLinks() {}

    public static void remember(DocumentStore documents, String claim) {
        var request = ClaimSpan.current();
        if (!request.active() || claim == null) return;
        try {
            var key = new Key("trace_submissions", claim);
            documents.atomic(tx -> {
                if (tx.read(key).isEmpty()) {
                    tx.putIfRevision(key, 0, "{\"trace\":\"" + request.traceId() + "\"}");
                }
                return null;
            });
        } catch (RuntimeException unavailable) {
            // A missing link must never invalidate or retry a completed claim.
        }
    }

    public static void attach(DocumentStore documents, String claim) {
        var review = ClaimSpan.current();
        if (!review.active()) return;
        try {
            documents.read(new Key("trace_submissions", claim))
                    .ifPresent(row -> review.submission(row.fields().required("trace").asText()));
        } catch (RuntimeException unavailable) {
            // Old claims and storage outages leave the review unlinked.
        }
    }
}
