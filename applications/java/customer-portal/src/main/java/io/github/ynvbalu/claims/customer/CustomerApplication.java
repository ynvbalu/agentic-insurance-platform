package io.github.ynvbalu.claims.customer;

import io.github.ynvbalu.claims.portal.PortalSecurity;
import io.github.ynvbalu.claims.portal.PortalStorage;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;

@SpringBootApplication
@Import({PortalSecurity.class, PortalStorage.class})
public class CustomerApplication {
    @Bean(destroyMethod = "close")
    ClaimsTelemetry telemetry() {
        return ClaimsTelemetry.configured(ClaimsTelemetry.Service.CUSTOMER);
    }

    public static void main(String[] args) {
        SpringApplication.run(CustomerApplication.class, args);
    }

    @Bean
    RuntimeClient runtimeClient(@Value("${claims.runtime-port:8080}") int port, ClaimsTelemetry telemetry) {
        String arn = System.getenv("AGENTCORE_RUNTIME_ARN");
        if ((arn != null) != (System.getenv("CLAIMS_AWS_TABLE") != null)) {
            throw new IllegalArgumentException("Runtime and storage must use the same backend");
        }
        return arn == null ? RuntimeClient.local(port, telemetry) : RuntimeClient.remote(arn, telemetry);
    }
}
