package io.github.ynvbalu.claims.core.storage;

import java.io.IOException;
import java.util.Map;

/** The caller supplies the authorized session independently of the untrusted reference. */
public interface PhotoStore {
    String save(String sessionId, String imageId, byte[] data, String mimeType) throws IOException;
    byte[] load(String sessionId, String reference, String mimeType) throws IOException;
}

final class PhotoKeys {
    private static final Map<String, String> EXTENSIONS = Map.of(
            "image/jpeg", ".jpg", "image/png", ".png", "image/webp", ".webp", "image/heic", ".heic");

    private PhotoKeys() {}

    static String id(String value) {
        if (value == null || !value.matches("[A-Za-z0-9_-]{1,200}")) {
            throw new IllegalArgumentException("Invalid evidence identifier");
        }
        return value;
    }

    static String extension(String mimeType) {
        if (mimeType == null || !EXTENSIONS.containsKey(mimeType)) {
            throw new IllegalArgumentException("Unsupported evidence image");
        }
        return EXTENSIONS.get(mimeType);
    }

    static String filename(String reference, String directory, String mimeType) {
        String suffix = extension(mimeType);
        if (reference == null || !reference.startsWith(directory) || !reference.endsWith(suffix)
                || reference.length() <= directory.length() + suffix.length()) {
            throw new IllegalArgumentException("Invalid evidence reference");
        }
        String imageId = reference.substring(directory.length(), reference.length() - suffix.length());
        return id(imageId) + suffix;
    }
}
