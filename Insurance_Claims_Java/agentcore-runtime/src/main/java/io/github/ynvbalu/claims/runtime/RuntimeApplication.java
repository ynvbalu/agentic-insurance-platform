package io.github.ynvbalu.claims.runtime;

import io.github.ynvbalu.claims.agents.ClaimsWorkflow;
import io.github.ynvbalu.claims.agents.MistralModel;
import io.github.ynvbalu.claims.agents.PolicyTools;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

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

    private static byte[] read(Path root, String ref) {
        try {
            Path photos = root.resolve("photos").toRealPath();
            Path file = photos.resolve(ref.substring("evidence://".length()));
            if (!file.startsWith(photos) || !file.equals(file.toRealPath()) || !Files.isRegularFile(file)) {
                throw new IllegalArgumentException("Invalid evidence");
            }
            return Files.readAllBytes(file);
        } catch (IOException e) {
            throw new IllegalArgumentException("Evidence unavailable");
        }
    }
}
