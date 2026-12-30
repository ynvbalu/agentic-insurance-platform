package io.github.ynvbalu.claims.adjuster;

import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.portal.PortalSecurity;
import io.github.ynvbalu.claims.portal.PortalStorage;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;

import java.time.Clock;
import java.util.UUID;

@SpringBootApplication
@Import({PortalStorage.class, PortalSecurity.class})
public class AdjusterApplication {
    @Bean(destroyMethod = "close")
    ClaimsTelemetry telemetry() {
        return ClaimsTelemetry.configured(ClaimsTelemetry.Service.ADJUSTER);
    }

    public static void main(String[] args) {
        SpringApplication.run(AdjusterApplication.class, args);
    }

    @Bean
    AdjusterService adjusterService(DocumentStore documents, @Value("${CLAIMS_AWS_TABLE:}") String table) {
        return new AdjusterService(documents, !table.isBlank(), Clock.systemUTC(), UUID::randomUUID);
    }
}
