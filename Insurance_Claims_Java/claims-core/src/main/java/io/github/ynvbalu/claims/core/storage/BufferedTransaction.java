package io.github.ynvbalu.claims.core.storage;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Optional;
import java.util.function.Function;

import static io.github.ynvbalu.claims.core.storage.DocumentStore.*;

/** Snapshot the first read, including absence. Coalesce repeated writes to the same key. */
final class BufferedTransaction implements Transaction {
    private final Function<Key, Optional<Document>> loader;
    private final Map<Key, Optional<Document>> reads = new LinkedHashMap<>();
    private final Map<Key, String> writes = new LinkedHashMap<>();

    BufferedTransaction(Function<Key, Optional<Document>> loader) {
        this.loader = loader;
    }

    @Override
    public Optional<Document> read(Key key) {
        var original = reads.computeIfAbsent(key, loader);
        if (!writes.containsKey(key)) return original;
        long revision = Math.incrementExact(original.map(Document::revision).orElse(0L));
        return Optional.of(new Document(key, revision, writes.get(key)));
    }

    @Override
    public void put(Key key, String json) {
        Documents.parse(json);
        reads.computeIfAbsent(key, loader);
        writes.put(key, json);
    }

    Map<Key, Optional<Document>> reads() {
        return Collections.unmodifiableMap(reads);
    }

    Map<Key, String> writes() {
        return Collections.unmodifiableMap(writes);
    }
}
