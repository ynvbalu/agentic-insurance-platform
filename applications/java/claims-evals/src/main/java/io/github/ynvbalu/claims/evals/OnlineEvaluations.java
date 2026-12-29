package io.github.ynvbalu.claims.evals;

import io.github.ynvbalu.claims.observability.LangfuseSettings;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.sql.SQLException;
import java.time.Duration;
import java.util.Map;
import java.util.Set;
import java.util.function.Consumer;
import java.util.function.LongSupplier;

import static io.github.ynvbalu.claims.evals.CompletedSubmissions.Submission;
import static java.nio.file.LinkOption.NOFOLLOW_LINKS;
import static java.nio.file.StandardOpenOption.*;

/** A bounded, single-consumer process. The application never calls or waits for this worker. */
public final class OnlineEvaluations {
    private static final Duration WINDOW = Duration.ofMinutes(10);
    private final CompletedSubmissions source;
    private final Path ledger;
    private final Limits limits;
    private final MistralJudge judge;
    private final LangfuseScores scores;
    private final Consumer<String> events;
    private final LongSupplier nanos;
    private final long start;
    private long cursor;
    private int calls;

    record Limits(int percent, int maxCalls) {
        Limits {
            if (percent < 1 || percent > 100 || maxCalls < 1 || maxCalls > 5) {
                throw new IllegalArgumentException("Invalid evaluation limits");
            }
        }

        static Limits read(Map<String, String> env) {
            for (String flag : Set.of("CLAIMS_ONLINE_EVAL_ENABLED", "CLAIMS_MISTRAL_JUDGE_ENABLED", "LANGFUSE_ENABLED")) {
                if (!"true".equals(env.get(flag))) throw new IllegalStateException("Disabled");
            }
            for (String forbidden : Set.of("CLAIMS_AWS_TABLE", "CLAIMS_EVIDENCE_BUCKET",
                    "AGENTCORE_RUNTIME_ARN", "CLAIMS_TRACE_LOOPBACK_PORT", "MISTRAL_SECRET_ARN")) {
                if (env.containsKey(forbidden)) throw new IllegalStateException("Local synthetic mode required");
            }
            return new Limits(Integer.parseInt(env.getOrDefault("CLAIMS_ONLINE_SAMPLE_PERCENT", "10")),
                    Integer.parseInt(env.getOrDefault("CLAIMS_ONLINE_MAX_CALLS", "5")));
        }

        boolean includes(String trace) {
            String bucket = LangfuseScores.key(trace, "sample").substring(0, 8);
            return Long.parseLong(bucket, 16) % 100 < percent;
        }
    }

    OnlineEvaluations(CompletedSubmissions source, Path ledger, Limits limits, MistralJudge judge,
                      LangfuseScores scores, Consumer<String> events) throws SQLException {
        this(source, ledger, limits, judge, scores, events, System::nanoTime);
    }

    OnlineEvaluations(CompletedSubmissions source, Path ledger, Limits limits, MistralJudge judge,
                      LangfuseScores scores, Consumer<String> events, LongSupplier nanos) throws SQLException {
        this.nanos = nanos;
        this.start = nanos.getAsLong();
        this.source = source;
        this.ledger = ledger;
        this.limits = limits;
        this.judge = judge;
        this.scores = scores;
        this.events = events;
        cursor = source.watermark(); // Opt-in applies to future completions only.
    }

    private boolean expired() {
        return nanos.getAsLong() - start >= WINDOW.toNanos();
    }

    void poll() throws SQLException, IOException {
        for (var submission : source.after(cursor)) {
            cursor = submission.cursor();
            process(submission);
        }
    }

    private void process(Submission submission) throws IOException {
        String id = submission.trace() == null ? "invalid-" + submission.cursor() : submission.trace();
        var receipt = ledger.resolve(LangfuseScores.key(id, "receipt") + ".txt");
        try {
            // Reserve before either external request. A crash leaves an explicit uncertain outcome.
            Files.writeString(receipt, "RESERVED\n", CREATE_NEW, WRITE);
        } catch (java.nio.file.FileAlreadyExistsException duplicate) {
            events.accept("DUPLICATE");
            return;
        }
        String outcome;
        if (submission.skip() != null) outcome = "SKIPPED_" + submission.skip().name();
        else if (!limits.includes(submission.trace())) outcome = "SKIPPED_SAMPLE";
        else if (calls >= limits.maxCalls()) outcome = "SKIPPED_BUDGET";
        else if (expired()) outcome = "SKIPPED_WINDOW";
        else outcome = evaluate(submission);
        Files.writeString(receipt, outcome + "\n", NOFOLLOW_LINKS, TRUNCATE_EXISTING, WRITE);
        events.accept(outcome);
    }

    private String evaluate(Submission submission) {
        calls++; // Failed attempts also consume the budget.
        Judgment judgment;
        try {
            judgment = judge.evaluate(submission.input());
        } catch (MistralJudge.Failure failure) {
            return "JUDGE_" + failure.getMessage(); // MistralJudge exposes fixed error codes only.
        } catch (RuntimeException failure) {
            return "JUDGE_ERROR";
        }
        try {
            if (expired()) return "SCORES_EXPIRED";
            var result = scores.publish(submission, judgment);
            return "SCORES_" + result.delivery().name() + " offered=" + result.offered();
        } catch (IOException | RuntimeException failure) {
            return "SCORES_ERROR";
        }
    }

    private void watch() throws SQLException, IOException, InterruptedException {
        events.accept("READY for new synthetic submissions");
        while (calls < limits.maxCalls() && !expired()) {
            poll();
            if (calls < limits.maxCalls() && !expired()) Thread.sleep(2_000);
        }
        events.accept("STOPPED judge_attempts=" + calls);
    }

    static Path localRun(Path root, String run) throws IOException {
        if (!Set.of("fixture", "live").contains(run)) throw new IllegalArgumentException("Unknown demo");
        Path directory = root.resolve(run);
        if (!Files.isDirectory(root, NOFOLLOW_LINKS) || !Files.isDirectory(directory, NOFOLLOW_LINKS)) {
            throw new IOException("Start the local demo first");
        }
        return directory;
    }

    public static void main(String[] args) {
        try {
            if (args.length != 1) throw new IllegalArgumentException("Choose one local demo");
            var env = System.getenv();
            var limits = Limits.read(env);
            Path root = Path.of(".local");
            var directory = localRun(root, args[0]);
            var settings = LangfuseSettings.read(root.resolve("langfuse.env"), "true").orElseThrow();
            var judge = MistralJudge.live(env, uri -> (HttpURLConnection) uri.toURL().openConnection(), true);
            Path ledger = directory.resolve("online-evaluations-v1");
            var privateMode = PosixFilePermissions.fromString("rwx------");
            if (!Files.exists(ledger, NOFOLLOW_LINKS)) {
                Files.createDirectory(ledger, PosixFilePermissions.asFileAttribute(privateMode));
            }
            if (!Files.isDirectory(ledger, NOFOLLOW_LINKS) || !Files.getPosixFilePermissions(ledger).equals(privateMode)) {
                throw new IOException("Private evaluation directory required");
            }
            try (var lockFile = FileChannel.open(root.resolve("online-evaluations.lock"), CREATE, WRITE, NOFOLLOW_LINKS);
                 var lock = lockFile.tryLock()) {
                if (lock == null) throw new IOException("Worker already active");
                var source = new CompletedSubmissions(directory.resolve("claims-java.sqlite3"));
                new OnlineEvaluations(source, ledger, limits, judge, LangfuseScores.live(settings), System.out::println).watch();
            }
        } catch (InterruptedException stopped) {
            Thread.currentThread().interrupt();
        } catch (Exception failed) {
            System.err.println("Worker stopped. Check opt-ins, private settings, local database and worker lock.");
            System.exit(1);
        }
    }
}
