package io.github.ynvbalu.claims.core.storage;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import static java.nio.file.LinkOption.NOFOLLOW_LINKS;
import static java.nio.file.StandardCopyOption.ATOMIC_MOVE;
import static java.nio.file.StandardCopyOption.REPLACE_EXISTING;

/** One private, caller-selected data directory per local installation or test. */
public final class LocalPhotoStore implements PhotoStore {
    private final Path photos;

    public LocalPhotoStore(Path dataDirectory) throws IOException {
        Path root = Files.createDirectories(dataDirectory).toRealPath();
        photos = root.resolve("photos");
        Files.createDirectories(photos);
        checkDirectory(photos);
    }

    private static void checkDirectory(Path directory) throws IOException {
        if (!Files.isDirectory(directory, NOFOLLOW_LINKS) || !directory.equals(directory.toRealPath())) {
            throw new IllegalArgumentException("Invalid evidence directory");
        }
    }

    @Override
    public String save(String sessionId, String imageId, byte[] data, String mimeType) throws IOException {
        Path directory = photos.resolve(PhotoKeys.id(sessionId));
        Path target = directory.resolve(PhotoKeys.id(imageId) + PhotoKeys.extension(mimeType));
        checkDirectory(photos);
        Files.createDirectories(directory);
        checkDirectory(directory);
        if (Files.isSymbolicLink(target)) throw new IllegalArgumentException("Invalid evidence destination");
        // Readers see the old complete upload or the new complete upload, even on a failed write.
        Path temporary = Files.createTempFile(directory, ".upload-", ".tmp");
        try {
            Files.write(temporary, data);
            Files.move(temporary, target, ATOMIC_MOVE, REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(temporary);
        }
        return target.toString();
    }

    @Override
    public byte[] load(String sessionId, String reference, String mimeType) throws IOException {
        Path directory = photos.resolve(PhotoKeys.id(sessionId));
        String name = PhotoKeys.filename(reference, directory + directory.getFileSystem().getSeparator(), mimeType);
        checkDirectory(photos);
        checkDirectory(directory);
        Path file = directory.resolve(name);
        if (Files.isSymbolicLink(file)) throw new IllegalArgumentException("Invalid evidence file");
        try (var input = Files.newInputStream(file, NOFOLLOW_LINKS)) {
            return input.readAllBytes();
        }
    }
}
