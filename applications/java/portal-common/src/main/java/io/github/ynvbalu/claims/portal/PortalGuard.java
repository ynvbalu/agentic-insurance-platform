package io.github.ynvbalu.claims.portal;

import io.github.ynvbalu.claims.core.ClaimTrace;
import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.JwtException;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.List;
import java.util.Set;

final class PortalGuard extends OncePerRequestFilter {
    private static final Set<String> LOOPBACK = Set.of("127.0.0.1", "::1", "0:0:0:0:0:0:0:1");
    private final String role;
    private final CognitoLogin login;

    PortalGuard(String role, CognitoLogin login) {
        this.role = role;
        this.login = login;
    }

    String role() {
        return role;
    }

    boolean trustedOrigin(HttpServletRequest request) {
        String origin = request.getHeader("Origin");
        if (login != null) return login.origin().equals(origin);
        String host = request.getHeader("Host");
        String peer = request.getRemoteAddr();
        if (peer == null || !LOOPBACK.contains(peer) || host == null
                || !host.matches("(?i)(localhost|127\\.0\\.0\\.1|\\[::1])(:[0-9]{1,5})?")) return false;
        if (origin != null) return origin.equals(request.getScheme() + "://" + host);
        // Local CLI clients do not send an Origin. Reject browser cross-site writes even without it.
        String site = request.getHeader("Sec-Fetch-Site");
        return safe(request) || site == null || "same-origin".equals(site);
    }

    private static boolean safe(HttpServletRequest request) {
        return "GET".equals(request.getMethod()) || "HEAD".equals(request.getMethod());
    }

    private static void json(HttpServletResponse response, int status, String body) throws IOException {
        response.setStatus(status);
        response.setContentType("application/json");
        response.getWriter().write(body);
    }

    static void error(HttpServletResponse response, int status, String detail, Reason reason) throws IOException {
        ClaimTrace.rejected("portal.access", status, reason);
        json(response, status, "{\"detail\":\"" + detail + "\"}");
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        response.setHeader("Cache-Control", "no-store");
        response.setHeader("Referrer-Policy", "no-referrer");
        response.setHeader("X-Content-Type-Options", "nosniff");
        String path = request.getRequestURI();
        boolean get = "GET".equals(request.getMethod());
        if (get && "/healthz".equals(path)) {
            json(response, 200, "{\"status\":\"ok\"}");
            return;
        }
        if ((login == null || !safe(request)) && !trustedOrigin(request)) {
            error(response, 403, login == null ? "Local access only" : "Invalid origin", Reason.ORIGIN_REJECTED);
            return;
        }
        String subject = "local";
        if (login != null) {
            if (get && "/signed-out".equals(path)) {
                response.setContentType("text/html;charset=UTF-8");
                response.getWriter().write("<!doctype html><title>Signed out</title><p>Signed out.</p>"
                        + "<a href=\"/\">Sign in again</a>");
                return;
            }
            if ("/auth/logout".equals(path)) {
                if ("POST".equals(request.getMethod())) login.logout(response);
                else error(response, 405, "Use POST to sign out", Reason.INVALID_METHOD);
                return;
            }
            try {
                if (get && "/auth/callback".equals(path)) {
                    login.callback(request, response);
                    return;
                }
                subject = login.subject(request);
            } catch (AccessDeniedException wrongRole) {
                error(response, 403, "Incorrect portal role", Reason.ROLE_REJECTED);
                return;
            } catch (JwtException | IllegalArgumentException invalid) {
                if (get && !path.startsWith("/api/")) login.login(response);
                else error(response, 401, "Sign-in required", Reason.SIGN_IN_REQUIRED);
                return;
            }
        }
        if (get && "/api/identity".equals(path)) {
            json(response, 200, login == null ? "{\"role\":null}" : "{\"role\":\"" + role + "\"}");
            return;
        }
        // Chrome sends Origin: null on form POSTs from a no-referrer page.
        // Keep the exact Origin check and never send a referrer to Cognito.
        if (login != null && get && ("/".equals(path) || path.matches("/[a-z-]+\\.html"))) {
            response.setHeader("Referrer-Policy", "same-origin");
        }
        var context = SecurityContextHolder.createEmptyContext();
        context.setAuthentication(UsernamePasswordAuthenticationToken.authenticated(subject, null,
                List.of(new SimpleGrantedAuthority("ROLE_" + role))));
        SecurityContextHolder.setContext(context);
        try {
            chain.doFilter(request, response);
        } finally {
            SecurityContextHolder.clearContext();
        }
    }
}
