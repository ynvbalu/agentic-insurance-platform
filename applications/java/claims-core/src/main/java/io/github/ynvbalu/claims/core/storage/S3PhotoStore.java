package io.github.ynvbalu.claims.core.storage;

import software.amazon.awssdk.core.sync.RequestBody;
import software.amazon.awssdk.services.s3.S3Client;
import software.amazon.awssdk.services.s3.model.NoSuchKeyException;

import java.io.FileNotFoundException;
import java.util.Objects;

/** The caller owns the SDK client. Encryption follows the bucket policy. */
public final class S3PhotoStore implements PhotoStore {
    private final S3Client client;
    private final String bucket;
    private final String root;

    public S3PhotoStore(S3Client client, String bucket, String prefix) {
        this.client = Objects.requireNonNull(client);
        if (bucket == null || !bucket.matches("[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]") || bucket.contains("..")) {
            throw new IllegalArgumentException("Invalid evidence bucket");
        }
        this.bucket = bucket;
        String path = prefix.replaceAll("^/+|/+$", "");
        if (!path.isEmpty()) {
            for (String part : path.split("/", -1)) PhotoKeys.id(part);
        }
        root = path.isEmpty() ? "photos/" : path + "/photos/";
    }

    @Override
    public String save(String sessionId, String imageId, byte[] data, String mimeType) {
        String key = root + PhotoKeys.id(sessionId) + "/" + PhotoKeys.id(imageId) + PhotoKeys.extension(mimeType);
        client.putObject(request -> request.bucket(bucket).key(key).contentType(mimeType), RequestBody.fromBytes(data));
        return "s3://" + bucket + "/" + key;
    }

    @Override
    public byte[] load(String sessionId, String reference, String mimeType) throws FileNotFoundException {
        String directory = root + PhotoKeys.id(sessionId) + "/";
        String name = PhotoKeys.filename(reference, "s3://" + bucket + "/" + directory, mimeType);
        try {
            return client.getObjectAsBytes(request -> request.bucket(bucket).key(directory + name)).asByteArray();
        } catch (NoSuchKeyException missing) {
            throw new FileNotFoundException("Missing photo");
        }
    }
}
