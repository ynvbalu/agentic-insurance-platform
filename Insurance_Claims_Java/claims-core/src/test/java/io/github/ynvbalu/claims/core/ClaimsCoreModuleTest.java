package io.github.ynvbalu.claims.core;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertThrows;

class ClaimsCoreModuleTest {
    @Test
    void keepsUnrelatedModulesOffTheClasspath() {
        ClassLoader loader = ClaimsCorePackage.class.getClassLoader();
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.agents.ClaimsAgentsPackage"));
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.customer.CustomerPortalPackage"));
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.adjuster.AdjusterPortalPackage"));
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.runtime.AgentCoreRuntimePackage"));
    }
}
