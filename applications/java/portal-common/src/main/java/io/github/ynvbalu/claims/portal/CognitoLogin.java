package io.github.ynvbalu.claims.portal;

import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.core.env.Environment;
import org.springframework.http.ResponseCookie;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.security.oauth2.jose.jws.SignatureAlgorithm;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtException;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

import static java.nio.charset.StandardCharsets.UTF_8;

/** Separate public clients, authorization code + PKCE, and a strictly scoped Cognito ID token. */
final class CognitoLogin {
    static final String TOKEN = "__Host-claims-id";
    static final String FLOW = "__Host-claims-login";
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Base64.Encoder BASE64 = Base64.getUrlEncoder().withoutPadding();

    record Settings(String role, String origin, String domain, String client, String issuer) {
        static Settings read(Environment env, String role) {
            String pool = env.getRequiredProperty("COGNITO_USER_POOL_ID");
            String origin = env.getRequiredProperty("PORTAL_ORIGIN");
            String domain = env.getRequiredProperty("COGNITO_DOMAIN");
            String client = env.getRequiredProperty("COGNITO_CLIENT_ID");
            if (!pool.matches("us-east-2_[A-Za-z0-9]+")
                    || !origin.matches("https://[a-z0-9.-]+")
                    || !domain.matches("https://[a-z0-9-]+\\.auth\\.us-east-2\\.amazoncognito\\.com")
                    || !client.matches("[a-zA-Z0-9]+")) {
                throw new IllegalStateException("Invalid Cognito settings");
            }
            return new Settings(role, origin, domain, client,
                    "https://cognito-idp.us-east-2.amazonaws.com/" + pool);
        }

        String callback() {
            return origin + "/auth/callback";
        }
    }

    interface Exchange {
        String exchange(String code, String verifier) throws IOException, InterruptedException;
    }

    private final Settings settings;
    private final JwtDecoder decoder;
    private final Exchange exchange;

    static CognitoLogin create(Settings settings) {
        var decoder = NimbusJwtDecoder.withJwkSetUri(settings.issuer() + "/.well-known/jwks.json")
                .jwsAlgorithm(SignatureAlgorithm.RS256).build();
        var http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();
        return new CognitoLogin(settings, decoder, (code, verifier) -> {
            String data = encode(Map.of("grant_type", "authorization_code", "client_id", settings.client(),
                    "redirect_uri", settings.callback(), "code", code, "code_verifier", verifier));
            var request = HttpRequest.newBuilder(URI.create(settings.domain() + "/oauth2/token"))
                    .header("Content-Type", "application/x-www-form-urlencoded")
                    .timeout(Duration.ofSeconds(10)).POST(HttpRequest.BodyPublishers.ofString(data)).build();
            var result = http.send(request, HttpResponse.BodyHandlers.ofString(UTF_8));
            if (result.statusCode() != 200) throw new IOException("Code exchange failed");
            var token = new ObjectMapper().readTree(result.body()).path("id_token");
            if (!token.isTextual() || token.textValue().isBlank()) throw new IOException("Missing token");
            return token.textValue();
        });
    }

    CognitoLogin(Settings settings, JwtDecoder decoder, Exchange exchange) {
        this.settings = settings;
        this.decoder = decoder;
        this.exchange = exchange;
    }

    String origin() {
        return settings.origin();
    }

    private static String encode(Map<String, String> params) {
        return params.entrySet().stream().map(e -> e.getKey() + "=" + URLEncoder.encode(e.getValue(), UTF_8))
                .collect(Collectors.joining("&"));
    }

    private static String random() {
        byte[] bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        return BASE64.encodeToString(bytes);
    }

    static String challenge(String verifier) {
        try {
            return BASE64.encodeToString(MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(UTF_8)));
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    private static String cookie(HttpServletRequest request, String name) {
        Cookie[] cookies = request.getCookies();
        if (cookies != null) {
            for (Cookie cookie : cookies) {
                if (cookie.getName().equals(name)) return cookie.getValue();
            }
        }
        return "";
    }

    private static void set(HttpServletResponse response, String name, String value, long maxAge) {
        response.addHeader("Set-Cookie", ResponseCookie.from(name, value)
                .path("/").secure(true).httpOnly(true).sameSite("Lax").maxAge(maxAge).build().toString());
    }

    private static void redirect(HttpServletResponse response, String location) {
        response.setStatus(303);
        response.setHeader("Location", location);
    }

    void login(HttpServletResponse response) {
        String state = random();
        String nonce = random();
        String verifier = random();
        set(response, FLOW, state + "." + nonce + "." + verifier, 300);
        redirect(response, settings.domain() + "/oauth2/authorize?" + encode(Map.of(
                "response_type", "code", "scope", "openid", "client_id", settings.client(),
                "redirect_uri", settings.callback(), "state", state, "nonce", nonce,
                "code_challenge", challenge(verifier), "code_challenge_method", "S256")));
    }

    void logout(HttpServletResponse response) {
        set(response, TOKEN, "", 0);
        set(response, FLOW, "", 0);
        redirect(response, settings.domain() + "/logout?" + encode(Map.of(
                "client_id", settings.client(), "logout_uri", settings.origin() + "/signed-out")));
    }

    void callback(HttpServletRequest request, HttpServletResponse response) throws IOException {
        String[] flow = cookie(request, FLOW).split("\\.", -1);
        set(response, FLOW, "", 0);
        String code = request.getParameter("code");
        if (flow.length != 3 || !List.of(flow).stream().allMatch(s -> s.matches("[a-zA-Z0-9_-]{43}"))
                || !flow[0].equals(request.getParameter("state")) || code == null || code.isBlank()) {
            PortalGuard.error(response, 400, "Invalid sign-in request", Reason.INVALID_REQUEST);
            return;
        }
        try {
            String token = exchange.exchange(code, flow[2]);
            verify(token, flow[1]);
            set(response, TOKEN, token, -1);
            redirect(response, settings.origin() + "/");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            PortalGuard.error(response, 401, "Sign-in required", Reason.SIGN_IN_REQUIRED);
        } catch (IOException | JwtException | IllegalArgumentException e) {
            PortalGuard.error(response, 401, "Sign-in required", Reason.SIGN_IN_REQUIRED);
        }
    }

    String subject(HttpServletRequest request) {
        return verify(cookie(request, TOKEN), null);
    }

    private String verify(String token, String nonce) {
        if (token.isBlank()) throw new JwtException("Missing ID token");
        var jwt = decoder.decode(token);
        var now = Instant.now();
        if (!settings.issuer().equals(String.valueOf(jwt.getClaims().get("iss")))
                || !List.of(settings.client()).equals(jwt.getAudience())
                || !"id".equals(jwt.getClaims().get("token_use"))
                || jwt.getSubject() == null || jwt.getSubject().isBlank()
                || jwt.getIssuedAt() == null || jwt.getIssuedAt().isAfter(now)
                || jwt.getExpiresAt() == null || !jwt.getExpiresAt().isAfter(now)
                || nonce != null && !nonce.equals(jwt.getClaims().get("nonce"))) {
            throw new JwtException("Invalid ID token");
        }
        if (!List.of(settings.role()).equals(jwt.getClaims().get("cognito:groups"))) {
            throw new AccessDeniedException("Incorrect portal role");
        }
        return jwt.getSubject();
    }
}
