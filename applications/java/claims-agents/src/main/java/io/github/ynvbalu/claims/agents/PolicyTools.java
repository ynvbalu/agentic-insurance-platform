package io.github.ynvbalu.claims.agents;

import com.google.adk.tools.Annotations.Schema;

import java.math.BigDecimal;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.function.Function;

/** One per turn. The injected lookup must be scoped to the authenticated customer. */
public final class PolicyTools {
    public record Policy(boolean active, Set<String> incidentTypes, BigDecimal limitDollars) {
        public Policy(boolean active, Set<String> incidentTypes, int limitDollars) {
            this(active, incidentTypes, BigDecimal.valueOf(limitDollars));
        }

        public Policy {
            incidentTypes = Set.copyOf(incidentTypes);
            if (limitDollars.signum() < 0) {
                throw new IllegalArgumentException("Negative policy limit");
            }
        }
    }

    private final Function<String, Optional<Policy>> lookup;
    private Policy selected;

    PolicyTools(Function<String, Optional<Policy>> lookup) {
        this.lookup = lookup;
    }

    @Schema(name = "identify_policy", description = "Look up the supplied policy before verifying coverage.")
    public Map<String, Object> identifyPolicy(
            @Schema(name = "policy_number", description = "Exact customer policy number") String number) {
        selected = lookup.apply(number).orElse(null);
        return Map.of("found", selected != null);
    }

    @Schema(name = "verify_coverage", description = "Check active status and incident coverage on the selected policy.")
    public Map<String, Object> verifyCoverage(
            @Schema(name = "incident_type", description = "collision or comprehensive") String type) {
        if (selected == null) {
            throw new IllegalStateException("Policy lookup required");
        }
        boolean covered = selected.active() && selected.incidentTypes().contains(type);
        return Map.of("covered", covered, "limit_dollars", covered ? selected.limitDollars() : BigDecimal.ZERO);
    }
}
