package io.github.ynvbalu.claims.runtime;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertThrows;

class AgentCoreRuntimeModuleTest {
    @Test
    void keepsUnrelatedModulesOffTheClasspath() {
        ClassLoader loader = AgentCoreRuntimePackage.class.getClassLoader();
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.customer.CustomerPortalPackage"));
        assertThrows(ClassNotFoundException.class,
                () -> loader.loadClass("io.github.ynvbalu.claims.adjuster.AdjusterPortalPackage"));
    }

    @Test
    void loadsRequiredModules() throws ClassNotFoundException {
        Class.forName("io.github.ynvbalu.claims.core.ClaimsCorePackage");
        Class.forName("io.github.ynvbalu.claims.agents.ClaimsAgentsPackage");
    }
}
