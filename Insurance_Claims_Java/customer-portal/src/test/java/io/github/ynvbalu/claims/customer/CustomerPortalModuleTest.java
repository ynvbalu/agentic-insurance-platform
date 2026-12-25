package io.github.ynvbalu.claims.customer;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertThrows;

class CustomerPortalModuleTest {
    @Test
    void keepsUnrelatedModulesOffTheClasspath() {
        ClassLoader loader = CustomerPortalPackage.class.getClassLoader();
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.adjuster.AdjusterPortalPackage"));
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.runtime.AgentCoreRuntimePackage"));
    }

    @Test
    void loadsRequiredModules() throws ClassNotFoundException {
        Class.forName("io.github.ynvbalu.claims.core.ClaimsCorePackage");
        Class.forName("io.github.ynvbalu.claims.agents.ClaimsAgentsPackage");
    }
}
