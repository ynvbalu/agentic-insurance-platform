package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.MistralModel;
import io.github.ynvbalu.claims.core.ClaimService;
import io.github.ynvbalu.claims.core.storage.LocalPhotoStore;
import io.github.ynvbalu.claims.core.storage.SqliteStore;
import java.time.Clock;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageInputStream;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.file.Path;

@SpringBootApplication
public class RuntimeApplication {
    public static void main(String[] args) {
        SpringApplication.run(RuntimeApplication.class, args);
    }

    @Bean
    DurableTurns turns(@Value("${claims.directory:.local/runtime}") Path directory) throws IOException {
        var store = new SessionFiles(directory.resolve("sessions"));
        String key = System.getenv("MISTRAL_API_KEY");
        boolean available = key != null && !key.isBlank();
        var service = new ClaimService(new SqliteStore(directory), Clock.systemUTC());
        var workflow = ClaimsWorkflow.backedBy(available ? MistralModel.create(key) : null,
                available ? MistralModel.vision(key) : null, service, ref -> read(directory, ref));
        return new DurableTurns(store, workflow);
    }

    static byte[] read(Path root, String ref) {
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
            var store = new LocalPhotoStore(root);
            String file = root.toRealPath().resolve("photos").resolve(relative).toString();
            byte[] bytes = store.load(session, file, mime);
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
