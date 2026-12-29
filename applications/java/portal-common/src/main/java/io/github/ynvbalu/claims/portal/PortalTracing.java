package io.github.ynvbalu.claims.portal;

import io.github.ynvbalu.claims.observability.ClaimSpan;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.github.ynvbalu.claims.observability.Operation;
import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;

/** Trace API requests, including early rejections. Exclude sign-in, health, assets and URL values. */
@Configuration(proxyBeanMethods = false)
class PortalTracing {
    @Bean
    FilterRegistrationBean<Filter> portalTrace(ClaimsTelemetry telemetry) {
        var registration = new FilterRegistrationBean<Filter>();
        registration.setEnabled(telemetry.enabled());
        registration.addUrlPatterns("/api/*");
        registration.setOrder(Ordered.HIGHEST_PRECEDENCE + 10);
        registration.setFilter((request, response, chain) -> {
            var operation = route(((HttpServletRequest) request).getRequestURI());
            if (operation == null) {
                chain.doFilter(request, response);
                return;
            }
            try (var step = telemetry.request(operation)) {
                try {
                    chain.doFilter(request, response);
                    step.http(((HttpServletResponse) response).getStatus());
                } catch (Exception failure) {
                    step.result(ClaimSpan.Result.FAILED);
                    throw failure;
                }
            }
        });
        return registration;
    }

    private static Operation route(String path) {
        return switch (path) {
            case "/api/session" -> Operation.START;
            case "/api/policies" -> Operation.POLICY;
            case "/api/queue" -> Operation.QUEUE;
            case "/api/history" -> Operation.AUDIT;
            default -> {
                if (path.matches("/api/session/[^/]+/message")) yield Operation.MESSAGE;
                if (path.matches("/api/session/[^/]+/history")) yield Operation.HISTORY;
                if (path.matches("/api/claims/[^/]+")) yield Operation.REVIEW;
                if (path.matches("/api/claims/[^/]+/decision")) yield Operation.DECISION;
                if (path.matches("/api/claims/[^/]+/photos/[^/]+")) yield Operation.PHOTO;
                yield null;
            }
        };
    }
}
