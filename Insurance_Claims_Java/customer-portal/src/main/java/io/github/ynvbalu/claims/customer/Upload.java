package io.github.ynvbalu.claims.customer;

import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import org.springframework.web.multipart.MultipartFile;

import javax.imageio.ImageIO;
import javax.imageio.stream.MemoryCacheImageInputStream;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;

import static io.github.ynvbalu.claims.customer.CustomerController.Failure;

record Upload(byte[] bytes, String mime, String filename) {
    private static final int MAX = 10 * 1024 * 1024;
    private static final Map<String, String> TYPES = Map.of("image/jpeg", "jpeg", "image/png", "png", "image/webp", "webp");
    private static final String TRAILER = "49454e44ae426082";

    static Upload validate(UUID turn, int index, MultipartFile image) {
        if (image.getSize() > MAX) throw new Failure(413, Reason.PHOTO_TOO_LARGE, "Photo exceeds the 10 MB limit");
        var mime = image.getContentType();
        if (mime == null || !TYPES.containsKey(mime) || image.isEmpty()) throw new Failure(400, Reason.UNSUPPORTED_PHOTO, "Unsupported photo");
        try (var input = image.getInputStream()) {
            byte[] data = input.readNBytes(MAX + 1);
            if (data.length > MAX) throw new Failure(413, Reason.PHOTO_TOO_LARGE, "Photo exceeds the 10 MB limit");
            String type = TYPES.get(mime);
            checkContainer(data, type);
            try (var stream = new MemoryCacheImageInputStream(new ByteArrayInputStream(data))) {
                var readers = ImageIO.getImageReaders(stream);
                if (!readers.hasNext()) throw new IOException();
                var reader = readers.next();
                try {
                    reader.setInput(stream);
                    if (!reader.getFormatName().equalsIgnoreCase(type)
                            || (long) reader.getWidth(0) * reader.getHeight(0) > 20_000_000
                            || reader.getNumImages(true) != 1) throw new IOException();
                    reader.addIIOReadWarningListener((source, warning) -> { throw new Failure(400, Reason.INVALID_PHOTO, "Invalid photo"); });
                    reader.read(0).flush();
                } finally {
                    reader.dispose();
                }
            }
            String hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));
            String suffix = type.equals("jpeg") ? "jpg" : type;
            return new Upload(data, mime, turn + "-" + index + "-" + hash + "." + suffix);
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        } catch (Failure error) {
            throw error;
        } catch (IOException | RuntimeException error) {
            throw new Failure(400, Reason.INVALID_PHOTO, "Invalid photo");
        }
    }

    private static void checkContainer(byte[] data, String type) throws IOException {
        int n = data.length;
        if (n < 20) throw new IOException();
        var bytes = ByteBuffer.wrap(data);
        switch (type) {
            case "jpeg" -> {
                if (bytes.getShort(n - 2) != (short) 0xffd9) throw new IOException();
            }
            case "webp" -> {
                if (bytes.order(ByteOrder.LITTLE_ENDIAN).getInt(4) != n - 8
                        || (new String(data, 12, 4, StandardCharsets.US_ASCII).equals("VP8X")
                        && (data[20] & 2) != 0)) throw new IOException();
            }
            case "png" -> {
                if (!HexFormat.of().formatHex(data, n - 8, n).equals(TRAILER)) throw new IOException();
                for (int pos = 8; pos < n;) {
                    if (pos > n - 12 || bytes.getInt(pos + 4) == 0x6163544c) throw new IOException(); // acTL
                    int length = bytes.getInt(pos);
                    if (length < 0 || length > n - pos - 12) throw new IOException();
                    pos += 12 + length;
                }
            }
        }
    }
}
