package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.MistralModel;
import io.github.ynvbalu.claims.core.ClaimService;
import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import software.amazon.awssdk.services.secretsmanager.SecretsManagerClient;
import java.time.Clock;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import io.github.ynvbalu.claims.observability.ClaimsTelemetry;
import io.github.ynvbalu.claims.observability.TraceHeaders;
import io.github.ynvbalu.claims.observability.ClaimSpan;
import io.github.ynvbalu.claims.observability.Operation;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.servlet.Filter;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageInputStream;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.file.Path;

@SpringBootApplication
public class RuntimeApplication {
    @Bean(destroyMethod = "close")
    ClaimsTelemetry telemetry() {
        return ClaimsTelemetry.configured(ClaimsTelemetry.Service.RUNTIME);
    }

    @Bean
    FilterRegistrationBean<Filter> invocationContext(ClaimsTelemetry telemetry) {
        FilterRegistrationBean<Filter> registration = new FilterRegistrationBean<>();
        registration.setEnabled(telemetry.enabled());
        registration.addUrlPatterns("/invocations");
        registration.setFilter((request, response, chain) -> {
            var http = (HttpServletRequest) request;
            try (var scope = TraceHeaders.receive(http.getHeader(TraceHeaders.PARENT));
                 var invocation = telemetry.request(Operation.RUNTIME)) {
                try {
                    chain.doFilter(request, response);
                    invocation.http(((HttpServletResponse) response).getStatus());
                } catch (Exception failure) {
                    invocation.result(ClaimSpan.Result.FAILED);
                    throw failure;
                }
            }
        });
        return registration;
    }

    public static void main(String[] args) {
        SpringApplication.run(RuntimeApplication.class, args);
    }

    @Bean
    ClaimStorage storage(@Value("${claims.directory:.local/runtime}") Path directory) throws IOException {
        return ClaimStorage.open(directory);
    }

    @Bean
    DurableTurns turns(ClaimStorage storage, @Value("${claims.fixture:false}") boolean fixture) {
        boolean remote = System.getenv("CLAIMS_AWS_TABLE") != null;
        if (fixture && remote) throw new IllegalArgumentException("Fixture requires local storage");
        var clock = Clock.systemUTC();
        var service = new ClaimService(storage.documents(), clock);
        String key = fixture ? null : remote ? secret() : System.getenv("MISTRAL_API_KEY");
        boolean available = key != null && !key.isBlank();
        var workflow = ClaimsWorkflow.backedBy(fixture ? new OfflineModel() : available ? textModel(key, remote) : null,
                fixture ? new OfflineModel() : available ? MistralModel.vision(key) : null, service,
                ref -> read(storage, ref));
        return new DurableTurns(new DocumentSessions(storage.documents(), clock), workflow);
    }

    static com.google.adk.models.BaseLlm textModel(String key, boolean remote) {
        if (!remote) return MistralModel.runtimeText(key);
        // The shared stack's MISTRAL_MODEL setting is for Python. This Java image
        // pins both adapters to Medium so a Small outage cannot block text calls.
        var model = MistralModel.vision(key);
        System.getLogger(RuntimeApplication.class.getName()).log(System.Logger.Level.INFO,
                "AgentCore text and photo model: " + model.model());
        return model;
    }

    private static String secret() {
        String arn = System.getenv("MISTRAL_SECRET_ARN");
        if (arn == null || !arn.matches("arn:aws:secretsmanager:us-east-2:[0-9]{12}:secret:[A-Za-z0-9_/.+=@-]+")) {
            throw new IllegalStateException("Invalid secret configuration");
        }
        try (var client = SecretsManagerClient.create()) {
            String value = client.getSecretValue(request -> request.secretId(arn)).secretString();
            if (value == null || value.isBlank()) throw new IllegalStateException("Missing model credential");
            return value;
        }
    }

    static byte[] read(Path root, String ref) {
        try (var storage = ClaimStorage.open(root)) {
            return read(storage, ref);
        } catch (IOException error) {
            throw new IllegalArgumentException("Evidence unavailable");
        }
    }

    private static byte[] read(ClaimStorage storage, String ref) {
        try {
            if (!ref.matches("evidence://[A-Za-z0-9_-]{1,200}/[A-Za-z0-9_-]{1,200}\\.(jpg|png|heic|webp)")) {
                throw new IllegalArgumentException("Invalid evidence");
            }
            String relative = ref.substring("evidence://".length());
            String session = relative.substring(0, relative.indexOf('/'));
            String mime = switch (ref.substring(ref.lastIndexOf('.') + 1)) {
                case "jpg" -> "image/jpeg";
                case "png" -> "image/png";
                case "heic" -> "image/heic";
                default -> "image/webp";
            };
            String file = storage.reference(session, relative.substring(session.length() + 1));
            byte[] bytes = storage.photos().load(session, file, mime);
            if (ref.endsWith(".webp")) {
                verifyWebP(bytes);
            }
            return bytes;
        } catch (IOException e) {
            throw new IllegalArgumentException("Evidence unavailable");
        }
    }

    // Verify pixels on the runtime's own JVM. Keep the original bytes for Mistral.
    private static void verifyWebP(byte[] bytes) throws IOException {
        try (var stream = new MemoryCacheImageInputStream(new ByteArrayInputStream(bytes))) {
            var readers = ImageIO.getImageReaders(stream);
            if (!readers.hasNext()) {
                throw new IOException("Cannot decode WebP");
            }
            var reader = readers.next();
            try {
                reader.setInput(stream);
                if (!"webp".equalsIgnoreCase(reader.getFormatName())
                        || (long) reader.getWidth(0) * reader.getHeight(0) > 25_000_000L) {
                    throw new IOException("Invalid WebP");
                }
                reader.read(0).flush();
            } finally {
                reader.dispose();
            }
        }
    }
}
