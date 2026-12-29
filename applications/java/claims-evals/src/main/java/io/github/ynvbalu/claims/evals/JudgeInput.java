package io.github.ynvbalu.claims.evals;

import java.util.Collections;
import java.util.EnumMap;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;

/** Manually minimized synthetic excerpts. Never pass a claim, trace, answer key or raw transcript. */
public final class JudgeInput {
    public enum Source { REQUEST, RECORD, DAMAGE, ASSESSMENT, REPLY }

    // Defense in depth only. A caller must review the synthetic excerpts before opting in.
    private static final Pattern UNSAFE = Pattern.compile(
            "(?i)[\\p{Cc}\\p{Cf}@]|://|\\b(?:POL-|CLM-|arn:|bearer\\b|password\\b)|api[_ -]?key\\b"
            + "|[0-9]{7}|[a-z0-9_\\-]{17,}");
    private final UUID reviewId = UUID.randomUUID();
    private final Map<Source, String> excerpts;

    public JudgeInput(Map<Source, String> synthetic) {
        var copy = new EnumMap<Source, String>(Source.class);
        copy.putAll(synthetic);
        if (!copy.containsKey(Source.REPLY) || copy.values().stream().anyMatch(text ->
                text == null || text.isBlank() || text.length() > 600 || UNSAFE.matcher(text).find())) {
            throw new IllegalArgumentException("Provide short, reviewed synthetic evidence and a reply");
        }
        excerpts = Collections.unmodifiableMap(copy);
    }

    public UUID reviewId() { return reviewId; }
    Map<Source, String> excerpts() { return excerpts; }
}
