package io.github.ynvbalu.claims.portal;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.core.env.Environment;
import org.springframework.security.authentication.AuthenticationManager;
import org.springframework.security.authentication.BadCredentialsException;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.csrf.CsrfFilter;

/** One role per executable. A partial AWS configuration must never enable the mock sign-in. */
@Configuration(proxyBeanMethods = false)
@EnableWebSecurity
@Import({PortalAssets.class, PortalTracing.class})
public class PortalSecurity {
    @Bean
    AuthenticationManager noPasswordLogin() {
        return authentication -> { throw new BadCredentialsException("Password login unavailable"); };
    }

    static PortalGuard guard(Environment env) {
        String role = env.getRequiredProperty("portal.role");
        String expected = switch (role) {
            case "customer" -> "client_portal";
            case "adjuster" -> "adjuster_portal";
            default -> throw new IllegalStateException("Invalid portal role");
        };
        if (!expected.equals(env.getRequiredProperty("portal"))) throw new IllegalStateException("Wrong portal");
        boolean cloud = env.containsProperty("CLAIMS_AWS_TABLE");
        if (!cloud && (env.getProperty("AWS_EXECUTION_ENV", "").startsWith("AWS_ECS")
                || env.containsProperty("AGENTCORE_RUNTIME_ARN") || env.containsProperty("COGNITO_CLIENT_ID")
                || env.containsProperty("PORTAL_ORIGIN") || "1".equals(env.getProperty("CLAIMS_AWS_IMAGE"))
                || "dynamodb".equalsIgnoreCase(env.getProperty("CLAIMS_STORE"))
                || "agentcore".equalsIgnoreCase(env.getProperty("AGENT_BACKEND")))) {
            throw new IllegalStateException("Incomplete AWS environment");
        }
        return new PortalGuard(role, cloud ? CognitoLogin.create(CognitoLogin.Settings.read(env, role)) : null);
    }

    @Bean
    SecurityFilterChain portalFilterChain(HttpSecurity http, Environment env) {
        var guard = guard(env);
        return http.sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .requestCache(AbstractHttpConfigurer::disable)
                .logout(AbstractHttpConfigurer::disable)
                // Existing fetch and multipart clients use browser-supplied Origin on every cloud write.
                .csrf(csrf -> csrf.ignoringRequestMatchers(guard::trustedOrigin))
                .addFilterBefore(guard, CsrfFilter.class)
                .authorizeHttpRequests(auth -> auth.anyRequest().hasRole(guard.role()))
                .build();
    }
}
