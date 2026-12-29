package io.github.ynvbalu.claims.evals;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.util.EnumMap;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;

import static io.github.ynvbalu.claims.evals.Judgment.*;

/** Compare only metrics labeled independently of the judge. Never feed these labels into its prompt. */
public final class Calibration {
    private Calibration() {}

    public enum LabelSource { REFERENCE, HUMAN }
    public enum Match { AGREEMENT, DISAGREEMENT, INSUFFICIENT_EVIDENCE }

    /** A separate evaluation record with no adjuster ID, claim ID, payment or free-text fields. */
    public record Feedback(UUID reviewId, LabelSource source, Map<Metric, Rating> labels) {
        public Feedback {
            Objects.requireNonNull(reviewId);
            Objects.requireNonNull(source);
            labels = Map.copyOf(labels);
            if (labels.isEmpty()) throw new IllegalArgumentException("Missing review labels");
            labels.forEach(Metric::validate);
        }
    }

    public static Feedback label(JudgeInput input, LabelSource source, Map<Metric, Rating> labels) {
        return new Feedback(input.reviewId(), source, validated(input, labels));
    }

    public record Comparison(Judgment judgment, LabelSource source, Map<Metric, Match> matches) {
        public Comparison {
            matches = Map.copyOf(matches);
        }

        @JsonProperty public long comparable() {
            return matches.values().stream().filter(m -> m != Match.INSUFFICIENT_EVIDENCE).count();
        }

        @JsonProperty public long agreements() {
            return matches.values().stream().filter(m -> m == Match.AGREEMENT).count();
        }

        @JsonProperty public boolean needsReview() {
            return matches.isEmpty() || agreements() != matches.size();
        }
    }

    public static Comparison compare(Judgment judgment, Feedback review) {
        if (!judgment.reviewId().equals(review.reviewId())) {
            throw new IllegalArgumentException("Different examples");
        }
        var matches = new EnumMap<Metric, Match>(Metric.class);
        review.labels().forEach((metric, label) -> {
            Integer observed = judgment.ratings().get(metric).score();
            Integer reference = label.score();
            matches.put(metric, observed == null || reference == null ? Match.INSUFFICIENT_EVIDENCE
                    : observed.equals(reference) ? Match.AGREEMENT : Match.DISAGREEMENT);
        });
        return new Comparison(judgment, review.source(), matches);
    }
}
