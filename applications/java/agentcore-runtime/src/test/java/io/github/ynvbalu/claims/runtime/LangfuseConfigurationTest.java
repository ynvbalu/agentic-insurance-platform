package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.util.Properties;

import static org.junit.jupiter.api.Assertions.*;

class LangfuseConfigurationTest {
    private static Properties fixture() {
        var p = new Properties();
        p.setProperty("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com");
        p.setProperty("LANGFUSE_PROJECT_ID", "synthetic-project");
        p.setProperty("LANGFUSE_TRACING_ENVIRONMENT", "local");
        p.setProperty("LANGFUSE_SECRET_KEY", "sk-lf-" + "fixture");
        return p;
    }

    @Test
    void disabledNeedsNoCredentials() {
        assertTrue(LangfuseConnectionIT.request(new Properties(), null).isEmpty());
        assertTrue(LangfuseConnectionIT.request(new Properties(), "false").isEmpty());
        assertTrue(LangfuseConnectionIT.request(fixture(), null).isEmpty());
    }

    @Test
    void rejectsUnsafeDestinationsAndIncompleteConfiguration() {
        assertThrows(IllegalArgumentException.class, () -> LangfuseConnectionIT.request(new Properties(), "true"));
        for (String key : fixture().stringPropertyNames()) {
            var p = fixture();
            p.remove(key);
            assertThrows(IllegalArgumentException.class, () -> LangfuseConnectionIT.request(p, "true"));
        }
        var p = fixture();
        p.setProperty("LANGFUSE_TRACING_ENVIRONMENT", "aws");
        assertThrows(IllegalArgumentException.class, () -> LangfuseConnectionIT.request(p, "true"));
        var unsafe = fixture();
        unsafe.setProperty("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com.example.org");
        assertThrows(IllegalArgumentException.class, () -> LangfuseConnectionIT.request(unsafe, "true"));
    }

    @Test
    void usesProjectHeadersAndOneSyntheticSpan() throws Exception {
        var req = LangfuseConnectionIT.request(fixture(), "true").orElseThrow();
        assertEquals("https://us.cloud.langfuse.com/api/public/otel/v1/traces", req.uri().toString());
        assertEquals("synthetic-project", req.headers().firstValue("langfuse-project-id").orElseThrow());
        assertEquals("4", req.headers().firstValue("x-langfuse-ingestion-version").orElseThrow());
        String body = LangfuseConnectionIT.sample();
        assertFalse(body.contains("synthetic-project"));
        assertFalse(body.contains("sk-lf-"));
        var spans = new ObjectMapper().readTree(body).at("/resourceSpans/0/scopeSpans/0/spans");
        assertEquals(1, spans.size());
        assertTrue(spans.get(0).path("traceId").asText().matches("[0-9a-f]{32}"));
        assertTrue(spans.get(0).path("spanId").asText().matches("[0-9a-f]{16}"));
        assertEquals("local", spans.get(0).at("/attributes/0/value/stringValue").asText());
    }
}
