package io.github.ynvbalu.claims.portal;

import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import io.github.ynvbalu.claims.core.storage.DocumentStore;
import io.github.ynvbalu.claims.core.storage.PhotoStore;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.io.IOException;
import java.nio.file.Path;

@Configuration(proxyBeanMethods = false)
public class PortalStorage {
    @Bean
    ClaimStorage claimStorage(@Value("${claims.directory:.local/runtime}") Path directory) throws IOException {
        return ClaimStorage.open(directory);
    }

    @Bean
    DocumentStore documents(ClaimStorage storage) { return storage.documents(); }

    @Bean
    PhotoStore photos(ClaimStorage storage) { return storage.photos(); }
}
