package io.github.ynvbalu.claims.portal;

import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import jakarta.servlet.http.Cookie;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;

import java.net.URI;
import java.net.URLDecoder;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.interfaces.RSAPublicKey;
import java.time.Instant;
import java.util.Date;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.junit.jupiter.api.Assertions.*;

class PortalSecurityTest {
    private static final String ORIGIN = "https://portal.example";
    private static final String ISSUER = "https://issuer.example/pool";
    private static final String DOMAIN = "https://login.example";
    private static final String CLIENT = "customer";
    private static KeyPair keys;

    @BeforeAll
    static void signingKey() throws Exception {
        var generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        keys = generator.generateKeyPair();
    }

    private static JWTClaimsSet.Builder token() {
        return new JWTClaimsSet.Builder().issuer(ISSUER).audience(CLIENT).subject("alice")
                .issueTime(Date.from(Instant.now().minusSeconds(10)))
                .expirationTime(Date.from(Instant.now().plusSeconds(60)))
                .claim("token_use", "id").claim("cognito:groups", List.of("customer"));
    }

    private static String sign(JWTClaimsSet.Builder claims) {
        var jwt = new SignedJWT(new JWSHeader(JWSAlgorithm.RS256), claims.build());
        try {
            jwt.sign(new RSASSASigner(keys.getPrivate()));
        } catch (Exception failure) {
            throw new AssertionError(failure);
        }
        return jwt.serialize();
    }

    private static PortalGuard cloud(String role, CognitoLogin.Exchange exchange) {
        var settings = new CognitoLogin.Settings(role, ORIGIN, DOMAIN, CLIENT, ISSUER);
        var decoder = NimbusJwtDecoder.withPublicKey((RSAPublicKey) keys.getPublic()).build();
        return new PortalGuard(role, new CognitoLogin(settings, decoder, exchange));
    }

    private final PortalGuard customer = cloud("customer", (code, verifier) -> fail("Unexpected exchange"));

    private static MockHttpServletRequest request(String method, String path) {
        var req = new MockHttpServletRequest(method, path);
        req.setRemoteAddr("127.0.0.1");
        req.addHeader("Host", "localhost:8001");
        return req;
    }

    private static MockHttpServletRequest authenticated(String method, JWTClaimsSet.Builder claims) {
        var req = request(method, "/api/claims");
        req.setCookies(new Cookie(CognitoLogin.TOKEN, sign(claims)));
        return req;
    }

    private static MockHttpServletResponse send(PortalGuard guard, MockHttpServletRequest req) throws Exception {
        var response = new MockHttpServletResponse();
        guard.doFilter(req, response, (ignored, res) -> {
            var principal = SecurityContextHolder.getContext().getAuthentication();
            assertTrue(principal.isAuthenticated());
            assertEquals("ROLE_" + guard.role(), principal.getAuthorities().iterator().next().getAuthority());
            res.getWriter().write(principal.getName());
        });
        assertNull(SecurityContextHolder.getContext().getAuthentication());
        assertEquals("no-store", response.getHeader("Cache-Control"));
        return response;
    }

    @Test
    void localRejectsRemotePeersRebindingAndCrossSiteWrites() throws Exception {
        var local = new PortalGuard("customer", null);
        assertEquals("{\"role\":null}", send(local, request("GET", "/api/identity")).getContentAsString());
        var localWrite = request("POST", "/api/start");
        localWrite.addHeader("Origin", "http://localhost:8001");
        assertEquals(200, send(local, localWrite).getStatus());
        var foreign = request("POST", "/api/start");
        foreign.addHeader("Origin", "http://localhost:8002");
        assertEquals(403, send(local, foreign).getStatus());
        var remote = request("GET", "/api/session");
        remote.setRemoteAddr("192.0.2.10");
        remote.addHeader("X-Forwarded-For", "127.0.0.1");
        assertEquals(403, send(local, remote).getStatus());
        var rebound = request("GET", "/api/session");
        rebound.removeHeader("Host");
        rebound.addHeader("Host", "foreign.example");
        assertEquals(403, send(local, rebound).getStatus());
        var crossSite = request("POST", "/api/start");
        crossSite.addHeader("Sec-Fetch-Site", "cross-site");
        assertEquals(403, send(local, crossSite).getStatus());
    }

    @Test
    void partialCloudSettingsAndMismatchedPortalFailClosed() {
        var env = new MockEnvironment().withProperty("portal.role", "customer")
                .withProperty("portal", "adjuster_portal");
        assertThrows(IllegalStateException.class, () -> PortalSecurity.guard(env));
        env.setProperty("portal", "client_portal");
        assertEquals("customer", PortalSecurity.guard(env).role());
        env.setProperty("AWS_EXECUTION_ENV", "AWS_ECS_FARGATE");
        assertThrows(IllegalStateException.class, () -> PortalSecurity.guard(env));
        env.setProperty("CLAIMS_AWS_TABLE", "demo");
        assertThrows(IllegalStateException.class, () -> PortalSecurity.guard(env));
        env.setProperty("PORTAL_ORIGIN", ORIGIN);
        env.setProperty("COGNITO_CLIENT_ID", CLIENT);
        env.setProperty("COGNITO_USER_POOL_ID", "us-east-2_demo");
        env.setProperty("COGNITO_DOMAIN", "https://demo.auth.us-east-2.amazoncognito.com");
        assertEquals("customer", PortalSecurity.guard(env).role());
        env.setProperty("COGNITO_DOMAIN", DOMAIN);
        assertThrows(IllegalStateException.class, () -> PortalSecurity.guard(env));
    }

    @Test
    void requiresSignedCurrentIdTokenFromThisIssuerAndClient() throws Exception {
        assertEquals(200, send(customer, request("GET", "/healthz")).getStatus());
        assertEquals(401, send(customer, request("GET", "/api/identity")).getStatus());
        var broken = request("GET", "/api/claims");
        broken.setCookies(new Cookie(CognitoLogin.TOKEN, sign(token()) + "bad"));
        assertEquals(401, send(customer, broken).getStatus());
        for (var invalid : List.of(token().issuer("https://other.example"), token().audience("different"),
                token().audience(List.of(CLIENT, "different")), token().claim("token_use", "access"),
                token().subject(""), token().issueTime(Date.from(Instant.now().plusSeconds(30))),
                token().expirationTime(Date.from(Instant.now().minusSeconds(1))))) {
            assertEquals(401, send(customer, authenticated("GET", invalid)).getStatus());
        }
        var valid = authenticated("GET", token());
        valid.addHeader("X-User-ID", "mallory");
        assertEquals("alice", send(customer, valid).getContentAsString());
    }

    @Test
    void bothPortalsRequireExactlyOneMatchingGroup() throws Exception {
        var adjuster = cloud("adjuster", (code, verifier) -> fail());
        assertEquals(403, send(adjuster, authenticated("GET", token())).getStatus());
        var staff = token().claim("cognito:groups", List.of("adjuster"));
        assertEquals(403, send(customer, authenticated("GET", staff)).getStatus());
        assertEquals(200, send(adjuster, authenticated("GET", staff)).getStatus());
        var both = token().claim("cognito:groups", List.of("adjuster", "customer"));
        assertEquals(403, send(customer, authenticated("GET", both)).getStatus());
        assertEquals(403, send(adjuster, authenticated("GET", both)).getStatus());
    }

    @Test
    void customerCannotOpenAdjusterPhotoOrSubmitDirectDecision() throws Exception {
        var adjuster = cloud("adjuster", (code, verifier) -> fail());
        var photo = authenticated("GET", token());
        photo.setRequestURI("/api/claims/CLM-DEMO/photos/0");
        assertEquals(403, send(adjuster, photo).getStatus());
        var decision = authenticated("POST", token());
        decision.setRequestURI("/api/claims/CLM-DEMO/decision");
        decision.addHeader("Origin", ORIGIN);
        assertEquals(403, send(adjuster, decision).getStatus());
        var history = authenticated("GET", token().claim("cognito:groups", List.of("adjuster")));
        history.setRequestURI("/api/session/demo/history");
        assertEquals(403, send(customer, history).getStatus());
    }

    @Test
    void onlyAuthenticatedPortalPagesAllowSameOriginFormReferrers() throws Exception {
        for (String role : List.of("customer", "adjuster")) {
            var guard = cloud(role, (code, verifier) -> fail("Unexpected exchange"));
            for (String page : List.of("/", "/index.html", role.equals("customer") ? "/chat.html" : "/queue.html")) {
                var req = authenticated("GET", token().claim("cognito:groups", List.of(role)));
                req.setRequestURI(page);
                var signedIn = send(guard, req);
                assertEquals(200, signedIn.getStatus());
                assertEquals("same-origin", signedIn.getHeader("Referrer-Policy"));
                assertEquals("no-referrer", send(guard, request("GET", page)).getHeader("Referrer-Policy"));
            }
            for (String path : List.of("/api/identity", "/auth/callback", "/signed-out", "/js/api.js")) {
                var req = authenticated("GET", token().claim("cognito:groups", List.of(role)));
                req.setRequestURI(path);
                assertEquals("no-referrer", send(guard, req).getHeader("Referrer-Policy"));
            }
            for (String origin : List.of("null", "https://other.example")) {
                var rejected = request("POST", "/auth/logout");
                rejected.addHeader("Origin", origin);
                assertEquals(403, send(guard, rejected).getStatus());
            }
        }
        assertEquals("no-referrer", send(new PortalGuard("customer", null),
                request("GET", "/")).getHeader("Referrer-Policy"));
    }

    @Test
    void cloudCsrfAndLogoutRequireExactOriginAndPost() throws Exception {
        for (String method : List.of("POST", "PUT", "PATCH", "DELETE")) {
            assertEquals(403, send(customer, authenticated(method, token())).getStatus());
            var foreign = authenticated(method, token());
            foreign.addHeader("Origin", ORIGIN + ".other.example");
            assertEquals(403, send(customer, foreign).getStatus());
            var valid = authenticated(method, token());
            valid.addHeader("Origin", ORIGIN);
            assertEquals(200, send(customer, valid).getStatus());
        }
        assertEquals(405, send(customer, request("GET", "/auth/logout")).getStatus());
        assertEquals(403, send(customer, request("POST", "/auth/logout")).getStatus());
        var logout = request("POST", "/auth/logout");
        logout.addHeader("Origin", ORIGIN);
        var response = send(customer, logout);
        assertEquals(303, response.getStatus());
        assertTrue(response.getHeader("Location").startsWith(DOMAIN + "/logout?"));
        assertEquals(ORIGIN + "/signed-out", params(response).get("logout_uri"));
        assertEquals(2, response.getHeaders("Set-Cookie").size());
        response.getHeaders("Set-Cookie").forEach(header -> assertTrue(header.contains("Max-Age=0")));
        assertEquals(200, send(customer, request("GET", "/signed-out")).getStatus());
    }

    private static Map<String, String> params(MockHttpServletResponse response) {
        var params = new HashMap<String, String>();
        for (String item : URI.create(response.getHeader("Location")).getRawQuery().split("&")) {
            var pair = item.split("=", 2);
            params.put(pair[0], URLDecoder.decode(pair[1], UTF_8));
        }
        return params;
    }

    @Test
    void authorizationBindsPkceStateNonceAndSecureCookies() throws Exception {
        var nonce = new AtomicReference<>("wrong");
        var exchange = new AtomicInteger();
        var start = send(customer, request("GET", "/"));
        assertEquals(303, start.getStatus());
        var params = params(start);
        assertEquals("S256", params.get("code_challenge_method"));
        assertEquals(ORIGIN + "/auth/callback", params.get("redirect_uri"));
        var login = cloud("customer", (code, verifier) -> {
            assertEquals("fixture", code);
            assertEquals(params.get("code_challenge"), CognitoLogin.challenge(verifier));
            exchange.incrementAndGet();
            return sign(token().claim("nonce", nonce.get()));
        });
        var req = request("GET", "/auth/callback");
        req.setCookies(start.getCookie(CognitoLogin.FLOW));
        req.setParameter("code", "fixture");
        req.setParameter("state", "wrong");
        assertEquals(400, send(login, req).getStatus());
        assertEquals(0, exchange.get());
        req.setParameter("state", params.get("state"));
        assertEquals(401, send(login, req).getStatus());
        nonce.set(params.get("nonce"));
        var success = send(login, req);
        assertEquals(303, success.getStatus());
        assertEquals(ORIGIN + "/", success.getHeader("Location"));
        assertEquals(2, exchange.get());
        assertNotNull(success.getCookie(CognitoLogin.TOKEN));
        for (var response : List.of(start, success)) {
            for (String header : response.getHeaders("Set-Cookie")) {
                assertTrue(header.contains("HttpOnly") && header.contains("Secure")
                        && header.contains("Path=/") && header.contains("SameSite=Lax"));
            }
        }
    }
}
