package io.github.ynvbalu.claims.portal;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.Resource;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.io.IOException;
import java.nio.charset.StandardCharsets;

/** Append a sign-out form to the shared browser script only when Cognito is active. */
@RestController
@ConditionalOnProperty(name = "CLAIMS_AWS_TABLE")
class PortalAssets {
    private final Resource api;

    PortalAssets(@Value("classpath:/static/js/api.js") Resource api) {
        this.api = api;
    }

    @GetMapping(value = "/js/api.js", produces = "text/javascript;charset=UTF-8")
    String script() throws IOException {
        return api.getContentAsString(StandardCharsets.UTF_8) + "\n;"
                + new ClassPathResource("claims-logout.js").getContentAsString(StandardCharsets.UTF_8);
    }
}
