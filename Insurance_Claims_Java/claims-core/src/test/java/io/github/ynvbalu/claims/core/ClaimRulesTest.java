package io.github.ynvbalu.claims.core;

import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static io.github.ynvbalu.claims.core.ClaimRules.*;
import static io.github.ynvbalu.claims.core.DecisionRules.*;
import static io.github.ynvbalu.claims.core.RepairRules.*;
import static org.junit.jupiter.api.Assertions.*;

class ClaimRulesTest {
    private static final String TIME = "2026-06-01T12:00:00+00:00";
    private static final Coverage COVER = new Coverage(true, false, new BigDecimal("500"), new BigDecimal("5000"));
    private static final Policy POLICY = new Policy("POL-DEMO", "demo-1", new Terms("CUST-A", "Test Driver",
            List.of("Test Driver"), COVER, "2026-01-01", "2026-12-31", List.of("unlisted_driver"), TIME));
    private static final Cause COLLISION = new Cause("collision", true, BigDecimal.ONE, "test");
    private static final Parts PARTS = new Parts(List.of("hood"), List.of());

    private static Claim claim(String date, String driver, Cause cause) {
        return new Claim("CLM-A", POLICY, new Incident(date, "10:00", "Test", "Impact", driver,
                true, false, false, "", false), new Evidence(List.of("Crumpled hood", "Side view"),
                "Impact", new BigDecimal("0.70"), "", "DEMO-1", List.of("a", "b")), cause);
    }

    @Test
    void localLookupRequiresTheWholeCustomerSuppliedIdentifier() {
        assertTrue(POLICY.matchesLocal("POL-DEMO", List.of("My VIN is demo-1.")));
        assertFalse(POLICY.matchesLocal("POL-DEMO", List.of("demo-12", "xDEMO-1")));
        assertFalse(POLICY.matchesLocal("POL-OTHER", List.of("DEMO-1")));
    }

    @Test
    void policyDatesAreInclusiveAndUnlistedDriversRequireReview() {
        for (String date : List.of("2026-01-01", "2026-12-31")) {
            assertEquals("covered", coverage(claim(date, "Test Driver", COLLISION)).status());
        }
        assertEquals("needs_review", coverage(claim("2026-05-01", "Other", COLLISION)).status());
        assertThrows(IllegalArgumentException.class, () -> new Coverage(true, true, BigDecimal.ZERO, BigDecimal.ZERO));
        assertThrows(IllegalArgumentException.class, () -> new Coverage(true, true, BigDecimal.ONE.negate(), BigDecimal.TEN));
    }

    @Test
    void uncertainExclusionDiffersFromConfirmedExclusion() {
        var uncertain = new Cause("collision", false, new BigDecimal("0.49"), "uncertain");
        var excluded = new Cause("collision", false, new BigDecimal("0.50"), "excluded");
        assertEquals("needs_review", coverage(claim("2026-05-01", "Test Driver", uncertain)).status());
        var outside = claim("2026-05-01", "Test Driver", excluded);
        var outcome = submit(outside, PARTS, Map.of(), List.of(), Set.of("OTHER"), TIME, null);
        assertEquals("pending_review", outcome.status());
        assertNull(outcome.assessment().costEstimate());
        assertNull(outcome.assessment().riskResult());
        assertEquals("deny", outcome.assessment().recommendation().recommendedAction());
        assertNull(outcome.denialReason());
        // The policy limit still applies when an adjuster overrides an uncovered recommendation.
        var override = resolve(outcome, new Decision("approve", COVER.limits(), "Verified correction"), TIME);
        assertFalse(override.claimsLog().matchedSystemSuggestion());
        assertEquals("Verified correction", override.claimsLog().overrideReason());
        for (String amount : List.of("-0.01", "5000.01")) {
            assertThrows(IllegalArgumentException.class, () ->
                    resolve(outcome, new Decision("approve", new BigDecimal(amount), ""), TIME));
        }
        assertThrows(IllegalArgumentException.class, () -> resolve(outcome, new Decision("approve", null, ""), TIME));
        assertThrows(IllegalArgumentException.class, () -> resolve(outcome, new Decision("unknown", null, ""), TIME));
    }

    @Test
    void riskBoundariesAndVehicleReuse() {
        var day29 = claim("2026-01-30", "Test Driver", COLLISION);
        var day30 = claim("2026-01-31", "Test Driver", COLLISION);
        assertEquals(List.of("new_policy"), risk(day29, List.of(), Set.of()).hardFraudSignals());
        var history = List.of(new History("old", "2025-01-30", null, null),
                new History("recent", "2025-01-31", null, null));
        assertEquals("clean", risk(day30, history, Set.of("CUST-A")).riskFlag());
        assertEquals(List.of("vin_reuse"), risk(day30, history, Set.of("CUST-B")).hardFraudSignals());
    }

    @Test
    void onlySupportedDamageSurvivesAndVisiblePartsWinTies() {
        var proposed = new Parts(List.of("hood", "hood", "engine", "radiator", "headlight"),
                List.of("hood", "airbag_system", "engine"));
        var result = supported(proposed, List.of("Bonnet and headlamp. Engine mount, radiator support."),
                List.of("Hood. No airbag damage. Suspension noise."));
        assertEquals(new Parts(List.of("hood", "headlight"), List.of("suspension")), result);
        assertThrows(IllegalArgumentException.class, () -> new Evidence(List.of(), "",
                new BigDecimal("1.01"), "", "DEMO-1", List.of("a", "b")));
    }

    @Test
    void duplicateClaimPreservesResolvedOutcomeAndSingleHistoryRow() {
        var claim = claim("2026-06-01", "Test Driver", COLLISION);
        var first = submit(claim, PARTS, Map.of(), List.of(), Set.of(), TIME, null);
        var done = resolve(first, new Decision("deny", null, "Manual denial"), TIME);
        var retry = submit(claim, PARTS, Map.of(), done.history(), Set.of(), TIME, done);
        assertSame(done, retry);
        assertEquals(1, retry.history().size());
        assertEquals("resolved", retry.status());
        assertThrows(IllegalStateException.class, () -> resolve(retry, new Decision("deny", null, ""), TIME));
        var other = new Claim("CLM-B", POLICY, claim.incident(), claim.evidence(), COLLISION);
        assertThrows(IllegalArgumentException.class, () -> submit(other, PARTS, Map.of(), List.of(), Set.of(), TIME, done));
    }

    @Test
    void modelAliasesArePricedOnceAndAmbiguousAssembliesRequireReview() {
        var original = claim("2026-05-01", "Test Driver", COLLISION);
        var evidence = new Evidence(List.of("Dented front fender and front wheel assembly damage",
                "Damaged engine components"), "Impact", BigDecimal.ONE, "", "DEMO-1", List.of("a", "b"));
        var input = new Claim("CLM-A", POLICY, original.incident(), evidence, COLLISION);
        var parts = new Parts(List.of("front_fender", "fender", "front_wheel_assembly", "engine_components"),
                List.of());
        var price = new Price(BigDecimal.valueOf(100), BigDecimal.ONE);
        var prices = Map.of("fender", price, "wheel_rim", price, "engine", price);
        var outcome = submit(input, parts, prices, List.of(), Set.of(), TIME, null);
        var estimate = outcome.assessment().costEstimate();
        assertEquals(List.of("fender"), estimate.pricedParts());
        assertEquals(List.of("front_wheel_assembly", "engine_components"), estimate.unknownParts());
        assertEquals(new BigDecimal("275.00"), estimate.estimatedCostHigh());
        assertEquals("pending_review", outcome.status());
        assertEquals("needs_manual_review", outcome.assessment().recommendation().recommendedAction());
        assertFalse(supported(new Parts(List.of("engine"), List.of()),
                evidence.photoDescriptions(), List.of()).photoParts().contains("engine"));
    }
}
