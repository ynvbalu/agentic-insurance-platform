package io.github.ynvbalu.claims.runtime;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.util.UUID;
import java.util.concurrent.locks.ReentrantLock;

import static java.nio.file.StandardCopyOption.ATOMIC_MOVE;
import static java.nio.file.StandardCopyOption.REPLACE_EXISTING;
import static java.nio.file.StandardOpenOption.CREATE;
import static java.nio.file.StandardOpenOption.WRITE;

/** Private local POSIX directory. The stable lock file survives checkpoint replacement. */
public final class SessionFiles implements DurableTurns.Store {
    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(com.fasterxml.jackson.core.JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .enable(DeserializationFeature.FAIL_ON_MISSING_CREATOR_PROPERTIES);
    private static final ReentrantLock[] STRIPES = new ReentrantLock[128];
    static {
        for (int i = 0; i < STRIPES.length; i++) {
            STRIPES[i] = new ReentrantLock();
        }
    }

    private final Path directory;

    public SessionFiles(Path directory) throws IOException {
        this.directory = Files.createDirectories(directory,
                PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------")));
    }

    static DurableTurns.Checkpoint decode(String document) throws IOException {
        var tree = JSON.readTree(document);
        if (!tree.path("format").isInt() || tree.path("format").intValue() != DurableTurns.FORMAT) {
            throw new IllegalStateException("Unsupported checkpoint version");
        }
        var checkpoint = JSON.treeToValue(tree, DurableTurns.Checkpoint.class);
        checkpoint.verify();
        return checkpoint;
    }

    @Override
    public DurableTurns.Checkpoint update(UUID id, DurableTurns.Change change) throws IOException {
        // FileChannel locks coordinate processes but overlapping locks in a JVM throw immediately.
        var stripe = STRIPES[Math.floorMod(id.hashCode(), STRIPES.length)];
        stripe.lock();
        try (var channel = FileChannel.open(directory.resolve(id + ".lock"), CREATE, WRITE);
             var lock = channel.lock()) {
            Path target = directory.resolve(id + ".json");
            var current = Files.notExists(target) ? null :
                    decode(Files.readString(target));
            var next = change.apply(current);
            if (next != current) {
                Path temp = Files.createTempFile(directory, id.toString(), ".tmp");
                try {
                    try (var file = FileChannel.open(temp, WRITE)) {
                        var data = ByteBuffer.wrap(JSON.writeValueAsBytes(next));
                        while (data.hasRemaining()) {
                            file.write(data);
                        }
                        file.force(true);
                    }
                    Files.move(temp, target, ATOMIC_MOVE, REPLACE_EXISTING);
                } finally {
                    Files.deleteIfExists(temp);
                }
            }
            return next;
        } finally {
            stripe.unlock();
        }
    }
}
