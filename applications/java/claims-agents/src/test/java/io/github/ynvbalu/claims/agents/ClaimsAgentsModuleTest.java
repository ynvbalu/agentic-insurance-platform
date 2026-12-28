package io.github.ynvbalu.claims.agents;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertThrows;

class ClaimsAgentsModuleTest {
    @Test
    void keepsUnrelatedModulesOffTheClasspath() {
        ClassLoader loader = ClaimsAgentsPackage.class.getClassLoader();
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.customer.CustomerPortalPackage"));
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.adjuster.AdjusterPortalPackage"));
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.runtime.AgentCoreRuntimePackage"));
    }

    @Test
    void loadsRequiredModules() throws ClassNotFoundException {
        Class.forName("io.github.ynvbalu.claims.core.ClaimsCorePackage");
    }
}
