package io.github.ynvbalu.claims.core;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Instant;
import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.*;
import java.util.regex.Pattern;

/** Pure rules for the synthetic demo. IDs, times and prior records come from the caller. */
public final class ClaimRules {
    private ClaimRules() {}

    public static final class Violation extends IllegalArgumentException {
        public final ClaimTrace.Reason reason;

        Violation(ClaimTrace.Reason reason, String detail) {
            super(detail);
            this.reason = reason;
        }
    }

    public record Coverage(boolean collision, boolean comprehensive, BigDecimal deductible, BigDecimal limits) {
        public Coverage {
            if (deductible.signum() < 0 || limits.signum() <= 0) {
                throw new Violation(ClaimTrace.Reason.INVALID_COVERAGE, "Invalid deductible or limit");
            }
        }
    }

    /** The policy snapshot carried by a claim excludes the stored VIN. */
    public record Terms(String policyholderId, String policyholderName, List<String> listedDrivers,
                        Coverage coverage, String effectiveDate, String expirationDate,
                        List<String> exclusions, String createdAt) {
        public Terms {
            policyholderName = policyholderName.strip();
            listedDrivers = listedDrivers.stream().map(String::strip).filter(s -> !s.isEmpty()).toList();
            exclusions = List.copyOf(exclusions);
            if (policyholderName.isEmpty() || listedDrivers.isEmpty()
                    || !Set.of("unlisted_driver", "commercial_use", "racing").containsAll(exclusions)) {
                throw new IllegalArgumentException("Invalid policy terms");
            }
            if (!LocalDate.parse(expirationDate).isAfter(LocalDate.parse(effectiveDate))) {
                throw new Violation(ClaimTrace.Reason.INVALID_POLICY_DATES, "Invalid policy terms");
            }
            Instant.parse(createdAt);
        }
    }

    public record Policy(String policyNumber, String vin, Terms terms) {
        public Policy {
            vin = vin.strip().toUpperCase(Locale.ROOT);
            if (vin.isEmpty() || !policyNumber.matches("POL-[A-Z0-9]{1,32}")) {
                throw new IllegalArgumentException("Invalid policy identity");
            }
        }

        public boolean matchesLocal(String number, List<String> messages) {
            var token = Pattern.compile("(?<![A-Z0-9])" + Pattern.quote(vin) + "(?![A-Z0-9])");
            return policyNumber.equals(number) && messages.stream()
                    .anyMatch(m -> token.matcher(m.toUpperCase(Locale.ROOT)).find());
        }
    }

    public record Incident(String incidentDate, String incidentTime, String location, String description,
                           String driverName, boolean isDrivable, boolean anyoneInjured,
                           boolean otherPartyInvolved, String otherPartyInfo, boolean policeReportFiled) {
        public Incident {
            LocalDate.parse(incidentDate);
        }
    }

    public record Evidence(List<String> photoDescriptions, String customerDamageDescription,
                           BigDecimal consistencyScore, String consistencyNote, String vin, List<String> photoRefs) {
        public Evidence {
            photoDescriptions = List.copyOf(photoDescriptions);
            photoRefs = List.copyOf(photoRefs);
            if (photoRefs.size() < 2) {
                throw new IllegalArgumentException("At least 2 photos are required. Only " + photoRefs.size()
                        + " actual uploaded photo(s) were found — ask the customer to attach more.");
            }
            probability(consistencyScore, "consistency_score");
        }
    }

    public record Cause(String incidentType, boolean causeCovered, BigDecimal coverageConfidence,
                        String coverageReasoning) {
        public Cause {
            probability(coverageConfidence, "coverage_confidence");
        }
    }

    private static void probability(BigDecimal value, String name) {
        if (value == null || value.signum() < 0 || value.compareTo(BigDecimal.ONE) > 0) {
            throw new IllegalArgumentException(name + " must be between 0.0 and 1.0.");
        }
    }

    public record Claim(String claimId, Policy policy, Incident incident, Evidence evidence, Cause cause) {
        public Claim {
            if (claimId.isBlank()) throw new IllegalArgumentException("Missing claim ID");
        }

        public boolean vinMatch() {
            return policy.vin().equals(evidence.vin());
        }
    }

    public record CoverageResult(String status, String reason, BigDecimal deductible, Boolean causeCovered,
                                 BigDecimal coverageConfidence) {}

    public static CoverageResult coverage(Claim claim) {
        var terms = claim.policy.terms;
        var loss = LocalDate.parse(claim.incident.incidentDate);
        var cover = terms.coverage;
        var cause = claim.cause;
        String type = cause.incidentType;
        if (loss.isBefore(LocalDate.parse(terms.effectiveDate)) || loss.isAfter(LocalDate.parse(terms.expirationDate))) {
            return new CoverageResult("not_covered", "Policy is not active on " + loss + " (active "
                    + terms.effectiveDate + " to " + terms.expirationDate + ").", cover.deductible, null, null);
        }
        boolean included = switch (type) {
            case "collision" -> cover.collision;
            case "comprehensive" -> cover.comprehensive;
            default -> false;
        };
        if (!included) {
            return new CoverageResult("not_covered", "Policy does not include " + type + " coverage.",
                    cover.deductible, null, null);
        }
        String driver = claim.incident.driverName;
        if (terms.exclusions.contains("unlisted_driver") && !driver.isEmpty() && !terms.listedDrivers.contains(driver)) {
            return new CoverageResult("needs_review", "'" + driver + "' is not on the policy's list of drivers ("
                    + String.join(", ", terms.listedDrivers) + ").", cover.deductible, null, null);
        }
        String status = "needs_review";
        String reason;
        if (cause.coverageConfidence.compareTo(new BigDecimal("0.5")) < 0) {
            reason = "Exclusion assessment inconclusive (confidence " + percent(cause.coverageConfidence)
                    + "): " + cause.coverageReasoning;
        } else if (!cause.causeCovered) {
            status = "not_covered";
            reason = cause.coverageReasoning;
        } else if (!claim.vinMatch()) {
            reason = "VIN on submitted evidence does not match the VIN on the policy.";
        } else {
            status = "covered";
            reason = Character.toUpperCase(type.charAt(0)) + type.substring(1)
                    + " coverage applies; policy active on date of loss; no exclusions triggered ("
                    + cause.coverageReasoning + ").";
        }
        return new CoverageResult(status, reason, cover.deductible, cause.causeCovered, cause.coverageConfidence);
    }

    static String percent(BigDecimal score) {
        return score.movePointRight(2).setScale(0, RoundingMode.HALF_EVEN) + "%";
    }

    public record History(String claimId, String date, String type, BigDecimal amount) {}
    public record Risk(String riskFlag, String reason, List<String> hardFraudSignals) {
        public Risk {
            hardFraudSignals = List.copyOf(hardFraudSignals);
        }
    }

    static String quoted(List<String> values) {
        return "['" + String.join("', '", values) + "']";
    }

    /** History is scoped to the holder. Prior VIN holders are scoped to the submitted vehicle. */
    public static Risk risk(Claim claim, List<History> history, Set<String> vinHolders) {
        var reasons = new ArrayList<String>();
        var signals = new ArrayList<String>();
        var terms = claim.policy.terms;
        var loss = LocalDate.parse(claim.incident.incidentDate);
        var recent = history.stream()
                .filter(h -> Math.abs(ChronoUnit.DAYS.between(loss, LocalDate.parse(h.date))) <= 365)
                .map(History::claimId).toList();
        if (recent.size() >= 2) {
            reasons.add(recent.size() + " claims filed by this policyholder within the last 365 days: "
                    + quoted(recent) + ".");
            signals.add("claim_frequency");
        }
        long age = ChronoUnit.DAYS.between(LocalDate.parse(terms.effectiveDate), loss);
        if (age >= 0 && age < 30) {
            reasons.add("Policy was only " + age + " day(s) old on the date of loss (effective "
                    + terms.effectiveDate + ").");
            signals.add("new_policy");
        }
        if (!claim.evidence.vin.isEmpty() && vinHolders.stream().anyMatch(id -> !terms.policyholderId.equals(id))) {
            reasons.add("Vehicle has prior claims under a different policyholder.");
            signals.add("vin_reuse");
        }
        var evidence = claim.evidence;
        if (evidence.consistencyScore.compareTo(CONSISTENCY_THRESHOLD) < 0) {
            reasons.add("Visible damage doesn't clearly match the incident description (consistency score "
                    + percent(evidence.consistencyScore) + "): " + (evidence.consistencyNote.isEmpty()
                    ? "no further detail given" : evidence.consistencyNote) + ".");
        }
        return reasons.isEmpty() ? new Risk("clean", "No unusual claim frequency or pattern found.", signals)
                : new Risk("needs_closer_look", String.join(" ", reasons), signals);
    }

    static final BigDecimal CONSISTENCY_THRESHOLD = new BigDecimal("0.7");
}
