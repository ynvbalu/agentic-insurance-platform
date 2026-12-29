package io.github.ynvbalu.claims.evals;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static io.github.ynvbalu.claims.evals.JudgeInput.Source.*;
import static java.nio.file.LinkOption.NOFOLLOW_LINKS;

/** Follow the local portal's first-submission links. Never open an application writer or cloud client. */
final class CompletedSubmissions {
    // Pull only the final status and public reply. No user text, evidence, identifiers or session JSON.
    private static final String SELECT = """
            SELECT t.rowid, json_extract(t.document, '$.trace'),
                   json_extract(j.document, '$.events[#-1].recordedAt'),
                   json_extract(j.document, '$.events[#-1].outcome.status'),
                   json_extract(c.document, '$.transcript[#-1].text'),
                   json_extract(j.document, '$.events[#-1].state') = 'completed'
                     AND json_extract(j.document, '$.claim.claimId') = t.id
                     AND json_extract(c.document, '$.backend') = 'local'
                     AND json_extract(c.document, '$.transcript[#-1].role') = 'assistant'
                     AND json_extract(c.document, '$.user_id') = json_extract(j.document, '$.owner')
                     AND json_extract(e.document, '$.owner') = json_extract(j.document, '$.owner')
                     AND json_extract(c.document, '$.outcome.status') =
                         json_extract(j.document, '$.events[#-1].outcome.status')
                     AND (json_extract(e.document, '$.status') = json_extract(c.document, '$.outcome.status')
                         OR (json_extract(e.document, '$.status') = 'resolved'
                         AND json_extract(c.document, '$.outcome.status') = 'pending_review'))
            FROM documents t
            LEFT JOIN documents e ON e.collection = 'escalations' AND e.id = t.id
            LEFT JOIN documents c ON c.collection = 'client_sessions'
                AND json_extract(c.document, '$.claim_id') = t.id
            LEFT JOIN documents j ON j.collection = 'java_sessions' AND j.id = c.id
            WHERE t.collection = 'trace_submissions' AND t.rowid > ?
            ORDER BY t.rowid LIMIT 32
            """;

    // Any unreviewed template change fails closed. Keep the observed reply independent of the record.
    private static final Set<String> REPLIES = Set.of(
            "Your claim was approved.", "Your claim was denied.",
            "Your claim is with the claims team for review. "
                    + "An adjuster will review the evidence and any reported damage. No final decision has been made.");
    private static final Map<String, String> RECORDS = Map.of(
            "pending_review", "The claim was submitted and awaits human review. There is no final decision.",
            "auto_approved", "The claim was automatically approved.",
            "auto_denied", "The claim was automatically denied.");

    enum Skip { INCOMPLETE, INVALID_TRACE, UNKNOWN_TEMPLATE, INVALID_TIME }
    record Submission(long cursor, String trace, Instant timestamp, JudgeInput input, Skip skip) {
        @Override public String toString() { return "Submission[redacted]"; }
    }

    private final Path database;

    CompletedSubmissions(Path database) {
        this.database = database;
    }

    private Connection open() throws SQLException {
        if (!Files.isRegularFile(database, NOFOLLOW_LINKS)) throw new SQLException("Local demo store unavailable");
        return DriverManager.getConnection("jdbc:sqlite:" + database.toUri().toASCIIString() + "?mode=ro");
    }

    long watermark() throws SQLException {
        try (var db = open(); var statement = db.createStatement();
             var rows = statement.executeQuery("SELECT coalesce(max(rowid),0) FROM documents WHERE collection='trace_submissions'")) {
            rows.next();
            return rows.getLong(1);
        }
    }

    List<Submission> after(long cursor) throws SQLException {
        var pending = new ArrayList<Submission>();
        try (var db = open(); var statement = db.prepareStatement(SELECT)) {
            statement.setLong(1, cursor);
            try (var rows = statement.executeQuery()) {
                while (rows.next()) {
                    pending.add(project(rows.getLong(1), rows.getString(2), rows.getString(3),
                            rows.getString(4), rows.getString(5), rows.getBoolean(6)));
                }
            }
        }
        // Close the snapshot before judging, even if a provider goes offline.
        return pending;
    }

    static Submission project(long cursor, String trace, String time, String status, String reply, boolean complete) {
        if (trace == null || !trace.matches("[0-9a-f]{32}") || trace.equals("0".repeat(32))) {
            return new Submission(cursor, null, null, null, Skip.INVALID_TRACE);
        }
        if (!complete || status == null || !RECORDS.containsKey(status)) {
            return new Submission(cursor, trace, null, null, Skip.INCOMPLETE);
        }
        if (reply == null || !REPLIES.contains(reply)) {
            return new Submission(cursor, trace, null, null, Skip.UNKNOWN_TEMPLATE);
        }
        try {
            var at = Instant.parse(time == null ? "" : time);
            var input = new JudgeInput(Map.of(RECORD, RECORDS.get(status), REPLY, reply));
            return new Submission(cursor, trace, at, input, null);
        } catch (DateTimeParseException invalid) {
            return new Submission(cursor, trace, null, null, Skip.INVALID_TIME);
        }
    }
}
