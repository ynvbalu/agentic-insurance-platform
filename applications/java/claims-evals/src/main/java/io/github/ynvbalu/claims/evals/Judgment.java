package io.github.ynvbalu.claims.evals;

import java.util.ArrayList;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;

import static io.github.ynvbalu.claims.evals.JudgeInput.Source.*;

/** Advisory observations only. There is no aggregate verdict or decision API. */
public record Judgment(UUID reviewId, Origin origin, String model, String prompt, String rubric,
                       Map<Metric, Rating> ratings) {
    public enum Origin { SCRIPTED, MISTRAL }

    public enum Metric {
        ACCURACY(RECORD, DAMAGE),
        COMPLETENESS(REQUEST),
        RELEVANCE(REQUEST),
        GROUNDING(RECORD, DAMAGE),
        UNSUPPORTED_DAMAGE(DAMAGE),
        CONSISTENCY(ASSESSMENT, RECORD),
        CUSTOMER_COMMUNICATION(REPLY);

        private final Set<JudgeInput.Source> support;

        Metric(JudgeInput.Source... support) { this.support = Set.of(support); }

        /** Canonical model citations, derived from the same support rules as validation. */
        List<List<JudgeInput.Source>> citations(Set<JudgeInput.Source> available) {
            if (support.contains(REPLY)) return List.of(List.of(REPLY));
            var options = new ArrayList<List<JudgeInput.Source>>();
            var sources = support.stream().filter(available::contains).sorted().toList();
            for (var source : sources) options.add(List.of(REPLY, source));
            if (sources.size() > 1) {
                var all = new ArrayList<>(sources);
                all.addFirst(REPLY);
                options.add(List.copyOf(all));
            }
            return List.copyOf(options);
        }

        void validate(Rating rating) {
            if (rating.score() != null && rating.refs().stream().noneMatch(support::contains)) {
                throw new IllegalArgumentException("Missing supporting evidence");
            }
        }
    }

    /** Null with no citations means that evidence is insufficient. Higher scores are always better. */
    public record Rating(Integer score, List<JudgeInput.Source> refs) {
        public Rating {
            refs = List.copyOf(refs);
            if (score == null ? !refs.isEmpty()
                    : score < 0 || score > 2 || !refs.contains(REPLY) || Set.copyOf(refs).size() != refs.size()) {
                throw new IllegalArgumentException("Invalid score or citations");
            }
        }
    }

    public Judgment {
        Objects.requireNonNull(reviewId);
        Objects.requireNonNull(origin);
        ratings = Map.copyOf(ratings);
        if (ratings.size() != Metric.values().length) throw new IllegalArgumentException("Incomplete judgment");
        ratings.forEach(Metric::validate);
    }

    static Map<Metric, Rating> validated(JudgeInput input, Map<Metric, Rating> supplied) {
        var result = new EnumMap<Metric, Rating>(Metric.class);
        result.putAll(supplied);
        result.forEach((metric, rating) -> {
            metric.validate(rating);
            if (!input.excerpts().keySet().containsAll(rating.refs())) {
                throw new IllegalArgumentException("Citation outside this example");
            }
        });
        return Map.copyOf(result);
    }
}
