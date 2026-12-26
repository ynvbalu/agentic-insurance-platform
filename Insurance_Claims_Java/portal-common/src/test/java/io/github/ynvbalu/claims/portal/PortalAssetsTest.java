package io.github.ynvbalu.claims.portal;

import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.mock.env.MockEnvironment;

import java.io.IOException;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.junit.jupiter.api.Assertions.*;

class PortalAssetsTest {
    @Test
    void onlyCloudRegistersTheOverride() {
        for (boolean cloud : new boolean[]{false, true}) {
            try (var ctx = new AnnotationConfigApplicationContext()) {
                var env = new MockEnvironment();
                if (cloud) env.setProperty("CLAIMS_AWS_TABLE", "demo");
                ctx.setEnvironment(env);
                ctx.register(PortalAssets.class);
                ctx.refresh();
                assertEquals(cloud, !ctx.getBeansOfType(PortalAssets.class).isEmpty());
            }
        }
    }

    @Test
    void preservesScriptsAndAddsPostLogoutInsideThePortalHeader() throws IOException {
        String original = "async function apiGet() {}";
        String script = new PortalAssets(new ByteArrayResource(original.getBytes(UTF_8))).script();
        assertTrue(script.startsWith(original + "\n;"));
        assertTrue(script.contains("form.method = \"post\""));
        assertTrue(script.contains("form.action = \"/auth/logout\""));
        assertTrue(script.contains("claims_session_id"));
        assertTrue(script.contains("claims_start_id"));
    }
}
