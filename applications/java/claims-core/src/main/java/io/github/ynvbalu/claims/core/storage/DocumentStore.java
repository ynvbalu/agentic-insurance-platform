package io.github.ynvbalu.claims.core.storage;

import com.fasterxml.jackson.databind.node.ObjectNode;

import java.util.Comparator;
import java.util.List;
import java.util.Optional;
import java.util.function.Function;
import java.util.function.Predicate;

/** Revision zero denotes absence. Each committed key advances once per transaction. */
public interface DocumentStore {
    record Key(String collection, String id) {
        public Key {
            validateName(collection);
            validateName(id);
        }
    }

    record Document(Key key, long revision, String json) {
        public Document {
            if (key == null || revision < 1) throw new IllegalArgumentException("Invalid document identity");
            Documents.parse(json);
        }

        public ObjectNode fields() {
            return Documents.parse(json);
        }
    }

    final class Conflict extends IllegalStateException {
        public Conflict() {
            super("Document revision changed");
        }
    }

    interface Transaction {
        Optional<Document> read(Key key);
        void put(Key key, String json);

        default void putIfRevision(Key key, long expected, String json) {
            if (read(key).map(Document::revision).orElse(0L) != expected) throw new Conflict();
            put(key, json);
        }

        default void merge(Key key, String fields) {
            var current = read(key).map(Document::fields).orElseGet(Documents::empty);
            Documents.merge(current, Documents.parse(fields));
            put(key, current.toString());
        }

        default void appendUnique(Key key, String field, List<?> values) {
            var current = read(key).map(Document::fields).orElseGet(Documents::empty);
            var array = current.withArrayProperty(validateName(field));
            for (var value : values) {
                var node = Documents.value(value);
                if (!array.valueStream().anyMatch(node::equals)) array.add(node);
            }
            put(key, current.toString());
        }
    }

    Optional<Document> read(Key key);
    List<Document> list(String collection);

    /** Filter and order small demo collections after loading every page, then apply the limit. */
    default List<Document> query(String collection, Predicate<Document> matches,
                                 Comparator<Document> order, int limit) {
        if (limit < 1) throw new IllegalArgumentException("Query limit must be positive");
        return list(collection).stream().filter(matches).sorted(order).limit(limit).toList();
    }

    /** May replay on a DynamoDB conflict. Keep I/O and other side effects outside the callback. */
    <T> T atomic(Function<Transaction, T> work);

    static String validateName(String name) {
        if (name == null || name.isBlank() || name.contains("/") || name.equals(".") || name.equals("..")) {
            throw new IllegalArgumentException("Invalid collection or document ID");
        }
        return name;
    }
}
