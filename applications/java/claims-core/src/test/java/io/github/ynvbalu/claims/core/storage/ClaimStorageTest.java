package io.github.ynvbalu.claims.core.storage;

import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import static org.junit.jupiter.api.Assertions.*;

class ClaimStorageTest {
    @Test
    void sharedDirectoryWithoutCloudOrSeedClaims(@TempDir Path directory) throws Exception {
        try (var first = ClaimStorage.open(directory, null, null);
             var second = ClaimStorage.open(directory, null, null)) {
            var price = new DocumentStore.Key("parts_pricing", "hood");
            assertEquals(1, second.documents().read(price).orElseThrow().revision());
            assertTrue(first.documents().list("policies").isEmpty());
            String ref = first.photos().save("session", "front", new byte[]{1}, "image/png");
            assertEquals(ref, second.reference("session", "front.png"));
            assertThrows(IllegalArgumentException.class, () -> first.reference("session", "../front.png"));
        }
        assertThrows(IllegalArgumentException.class, () -> ClaimStorage.open(directory, "table", null));
        assertThrows(IllegalArgumentException.class, () -> ClaimStorage.open(directory, null, "bucket"));
    }
}
