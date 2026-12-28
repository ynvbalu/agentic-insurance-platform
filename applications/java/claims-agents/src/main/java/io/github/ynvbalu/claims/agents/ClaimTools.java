package io.github.ynvbalu.claims.agents;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.*;
import io.github.ynvbalu.claims.core.ClaimRules;
import io.github.ynvbalu.claims.core.ClaimService;
import io.github.ynvbalu.claims.core.RepairRules;

import java.time.LocalDate;
import java.util.*;
import java.util.regex.Pattern;

/** One instance per ADK invocation. Only the session supplies identity and photo references. */
final class ClaimTools {
    private static final ObjectMapper JSON = com.fasterxml.jackson.databind.json.JsonMapper.builder()
            .propertyNamingStrategy(PropertyNamingStrategies.SNAKE_CASE)
            .enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(DeserializationFeature.FAIL_ON_MISSING_CREATOR_PROPERTIES)
            .enable(DeserializationFeature.FAIL_ON_NULL_CREATOR_PROPERTIES)
            .enable(DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES)
            .disable(MapperFeature.ALLOW_COERCION_OF_SCALARS).build();
    private static final Pattern VIN = Pattern.compile("(?i)\\bVIN(?:\\s+is\\b)?(?:\\s*[:#]\\s*|\\s+)([a-z0-9_-]{1,64})\\b");
    static final String INTAKE = """
            Intake: extract one JSON object with exactly these fields.
            Copy incident_date (YYYY-MM-DD), incident_time, location, description (the incident and
            reported damage), driver_name and other_party_info verbatim from the customer's text.
            Use an empty string for missing optional time and other party info.
            Use JSON booleans for is_drivable, anyone_injured, other_party_involved and police_report_filed.
            If a required fact is missing, return {}. No markdown.
            """;

    private final ClaimService service;
    private final String owner;
    private final String session;
    private ClaimRules.Policy policy;
    private ClaimRules.Incident incident;
    private String vin;
    private String report;

    ClaimTools(ClaimService service, String owner, String session) {
        this.service = service;
        this.owner = owner;
        this.session = session;
    }

    Optional<PolicyTools.Policy> identify(ClaimsWorkflow.Claim claim) {
        var found = service.identify(owner, claim.policyNumber(), List.of(claim.description()));
        if (found.isEmpty()) return Optional.empty();
        policy = found.get();
        var match = VIN.matcher(claim.description());
        if (match.find()) {
            vin = match.group(1).toUpperCase(Locale.ROOT);
            while (match.find()) {
                if (!vin.equalsIgnoreCase(match.group(1))) return Optional.empty();
            }
        } else if (policy.matchesLocal(claim.policyNumber(), List.of(claim.description()))) {
            vin = policy.vin();
        } else {
            return Optional.empty();
        }
        if (!vin.equals(policy.vin()) && policy.matchesLocal(claim.policyNumber(), List.of(claim.description()))) {
            return Optional.empty();
        }
        report = claim.description().replaceAll("(?i)" + Pattern.quote(vin), "[removed]")
                .replaceAll("(?i)" + Pattern.quote(policy.vin()), "[removed]");
        var coverage = policy.terms().coverage();
        var types = new HashSet<String>();
        if (coverage.collision()) types.add("collision");
        if (coverage.comprehensive()) types.add("comprehensive");
        return Optional.of(new PolicyTools.Policy(true, types, coverage.limits()));
    }

    String report() {
        return report;
    }

    boolean collect(String response) {
        try {
            if (JSON.readTree(response) instanceof com.fasterxml.jackson.databind.node.ObjectNode obj
                    && obj.isEmpty()) return false;
            incident = JSON.readValue(response, ClaimRules.Incident.class);
        } catch (JsonProcessingException | java.time.DateTimeException invalid) {
            throw new IllegalArgumentException("Invalid intake response");
        }
        if (incident == null || incident.driverName().isBlank() || incident.location().isBlank()
                || incident.description().isBlank()) return false;
        for (var value : List.of(incident.incidentDate(), incident.incidentTime(), incident.driverName(),
                incident.description(), incident.location(), incident.otherPartyInfo())) {
            if (!report.contains(value)) throw new IllegalArgumentException("Unsupported incident detail");
        }
        return true;
    }

    boolean active() {
        var date = LocalDate.parse(incident.incidentDate());
        return !date.isBefore(LocalDate.parse(policy.terms().effectiveDate()))
                && !date.isAfter(LocalDate.parse(policy.terms().expirationDate()));
    }

    Map<String, Object> assessmentInput(ClaimsWorkflow.Claim claim) {
        return Map.of("incident_type", claim.incidentType(), "description", incident.description(),
                "exclusions", policy.terms().exclusions());
    }

    void checkPhotos(List<String> refs) {
        String prefix = "evidence://" + session + "/";
        if (refs.size() > 6 || refs.stream().anyMatch(ref -> !ref.startsWith(prefix)
                || !ref.substring(prefix.length()).matches("[A-Za-z0-9_-]{1,200}\\.(jpg|png|webp|heic)"))) {
            throw new IllegalArgumentException("Invalid session evidence");
        }
    }

    DamageAssessment assess(String response, int count) {
        var candidate = DamageAssessment.parse(response, count);
        var supported = RepairRules.supported(new RepairRules.Parts(candidate.photoParts(), candidate.reportedParts()),
                candidate.photoDescriptions(), List.of(report));
        return new DamageAssessment(candidate.photoDescriptions(), candidate.consistencyScore(),
                candidate.consistencyNote(), supported.photoParts(), supported.reportedParts(),
                candidate.inferredParts().stream().map(RepairRules::canonicalPart).distinct()
                        .filter(part -> !supported.photoParts().contains(part) && !supported.reportedParts().contains(part))
                        .toList(),
                candidate.causeCovered(), candidate.coverageConfidence(), candidate.coverageReasoning());
    }

    String submit(ClaimsWorkflow.Claim claim, DamageAssessment observation) {
        var evidence = new ClaimRules.Evidence(observation.photoDescriptions(), report,
                observation.consistencyScore(), observation.consistencyNote(), vin, claim.evidence());
        var cause = new ClaimRules.Cause(claim.incidentType(), observation.causeCovered(),
                observation.coverageConfidence(), observation.coverageReasoning());
        var input = new ClaimRules.Claim(claim.claimId(), policy, incident, evidence, cause);
        // Inferred components stay in the assessment handoff and never enter the parts list.
        var parts = new RepairRules.Parts(observation.photoParts(), observation.reportedParts());
        var outcome = service.submit(owner, input, parts, List.of(claim.description()));
        return outcome.status();
    }
}
