package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.MistralModel;
import io.github.ynvbalu.claims.agents.PolicyTools;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageInputStream;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Optional;
import java.util.Set;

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
        // The synthetic policy fixture is local to the proof of concept.
        var workflow = new ClaimsWorkflow(available ? MistralModel.create(key) : null,
                available ? MistralModel.withPhotos(key, ref -> read(directory, ref)) : null,
                number -> "POL-A1234567".equals(number)
                        ? Optional.of(new PolicyTools.Policy(true, Set.of("collision"), 5000)) : Optional.empty());
        return new DurableTurns(store, workflow);
    }

    static byte[] read(Path root, String ref) {
        try {
            Path photos = root.resolve("photos").toRealPath();
            Path file = photos.resolve(ref.substring("evidence://".length()));
            if (!file.startsWith(photos) || !file.equals(file.toRealPath()) || !Files.isRegularFile(file)) {
                throw new IllegalArgumentException("Invalid evidence");
            }
            byte[] bytes = Files.readAllBytes(file);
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
