package io.github.ynvbalu.claims.core;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.*;
import java.util.regex.Pattern;

import static io.github.ynvbalu.claims.core.ClaimRules.*;

/** Retain only damage supported by the corresponding photo or customer description. */
public final class RepairRules {
    private RepairRules() {}

    private static final BigDecimal LABOR_RATE = BigDecimal.valueOf(120);
    private static final BigDecimal LOW = new BigDecimal("0.90");
    private static final BigDecimal HIGH = new BigDecimal("1.25");
    private static final Map<String, String> ALIASES = Map.of(
            "headlight", "head\\s*(?:light|lamp)", "taillight", "tail\\s*(?:light|lamp)",
            "airbag_system", "air\\s*bag(?: system)?", "hood", "hood|bonnet",
            "engine", "engine(?! (?:mount|components?|bay|compartment))", "radiator", "radiator(?! support)");
    private static final Pattern CLAUSE = Pattern.compile("[.!?,;\\n]|\\b(?:but|however)\\b");
    private static final Pattern NEGATION = Pattern.compile(
            "\\b(?:no|not|never|without|undamaged|intact|unbroken|unaffected|unharmed|fine|unsure|unclear|unconfirmed|unknown)\\b|n't\\b");
    private static final Pattern SYMPTOM = Pattern.compile(
            "(?i)\\b(?:grinding|noise|noisy|broken|damaged|rattling|bent)\\b");

    // Directional variants share one price. A wheel assembly and unspecified engine
    // components do not identify a specific catalog item and must remain unpriced.
    public static String canonicalPart(String id) {
        return switch (id) {
            case "front_fender", "left_front_fender", "right_front_fender",
                    "front_left_fender", "front_right_fender" -> "fender";
            case "headlamp", "head_light", "front_headlight", "left_headlight", "right_headlight" -> "headlight";
            case "tail_light", "tail_lamp", "taillamp" -> "taillight";
            case "bonnet" -> "hood";
            case "front_wheel_rim", "rear_wheel_rim" -> "wheel_rim";
            default -> id;
        };
    }

    public record Parts(List<String> photoParts, List<String> reportedParts) {
        public Parts {
            photoParts = photoParts.stream().map(RepairRules::canonicalPart).distinct().toList();
            reportedParts = reportedParts.stream().map(RepairRules::canonicalPart).distinct().toList();
        }
    }

    public record Price(BigDecimal partCost, BigDecimal laborHours) {
        public Price {
            if (partCost.signum() < 0 || laborHours.signum() < 0) {
                throw new IllegalArgumentException("Negative price or labor");
            }
        }
    }

    public record Line(String provenance, BigDecimal score, BigDecimal estimatedCostLow,
                       BigDecimal estimatedCostHigh) {}
    public record Estimate(List<String> pricedParts, List<String> unknownParts, Map<String, Line> partProvenance,
                           BigDecimal estimatedCostLow, BigDecimal estimatedCostHigh, BigDecimal policyLimit,
                           boolean exceedsLimit, BigDecimal insurableAmount) {
        public Estimate {
            pricedParts = List.copyOf(pricedParts);
            unknownParts = List.copyOf(unknownParts);
            partProvenance = Map.copyOf(partProvenance);
        }
    }

    private static boolean mentioned(String part, List<String> sources) {
        if (!part.matches("[a-z][a-z_]{0,63}")) return false;
        var word = Pattern.compile("\\b(?:" + ALIASES.getOrDefault(part, part.replace('_', ' ')) + ")s?\\b");
        for (String source : sources) {
            String text = source.toLowerCase(Locale.ROOT).replaceAll("[-_ \\t]+", " ");
            for (String clause : CLAUSE.split(text)) {
                if (word.matcher(clause).find() && !NEGATION.matcher(clause).find()) return true;
            }
        }
        return false;
    }

    public static Parts supported(Parts proposed, List<String> descriptions, List<String> messages) {
        var visible = new LinkedHashSet<String>();
        for (String part : proposed.photoParts) {
            if (mentioned(part, descriptions)) visible.add(part);
        }
        var reported = new LinkedHashSet<>(proposed.reportedParts);
        reported.addAll(proposed.photoParts);
        reported.removeIf(part -> visible.contains(part) || !mentioned(part, messages));
        if (!visible.contains("suspension") && mentioned("suspension",
                messages.stream().filter(m -> SYMPTOM.matcher(m).find()).toList())) {
            reported.add("suspension");
        }
        return new Parts(List.copyOf(visible), List.copyOf(reported));
    }

    static BigDecimal cents(BigDecimal value) {
        return value.setScale(2, RoundingMode.HALF_EVEN);
    }

    public static Estimate estimate(Claim claim, Parts proposed, Map<String, Price> prices) {
        var evidence = claim.evidence();
        var parts = supported(proposed, evidence.photoDescriptions(), List.of(evidence.customerDamageDescription()));
        var priced = new ArrayList<String>();
        var unknown = new ArrayList<String>();
        var lines = new LinkedHashMap<String, Line>();
        var subtotal = BigDecimal.ZERO;
        var all = new LinkedHashSet<>(parts.photoParts);
        all.addAll(parts.reportedParts);
        for (var part : all) {
            boolean visible = parts.photoParts.contains(part);
            var score = visible || evidence.consistencyScore().compareTo(CONSISTENCY_THRESHOLD) >= 0
                    ? BigDecimal.ONE : evidence.consistencyScore();
            var source = visible ? "photo_confirmed" : "claimed_only";
            var price = prices.get(part);
            if (price == null) {
                unknown.add(part);
                lines.put(part, new Line(source, score, null, null));
            } else {
                priced.add(part);
                var cost = price.partCost.add(price.laborHours.multiply(LABOR_RATE));
                subtotal = subtotal.add(cost);
                lines.put(part, new Line(source, score, cents(cost.multiply(LOW)), cents(cost.multiply(HIGH))));
            }
        }
        // Sum before rounding. The limit comparison uses the unrounded upper bound.
        var limit = claim.policy().terms().coverage().limits();
        var high = subtotal.multiply(HIGH);
        return new Estimate(priced, unknown, lines, cents(subtotal.multiply(LOW)), cents(high),
                limit, high.compareTo(limit) > 0, cents(high).min(limit));
    }
}
