package io.github.ynvbalu.claims.core.storage;

import software.amazon.awssdk.services.dynamodb.DynamoDbClient;
import software.amazon.awssdk.services.dynamodb.model.AttributeValue;
import software.amazon.awssdk.services.dynamodb.model.ConditionCheck;
import software.amazon.awssdk.services.dynamodb.model.GetItemRequest;
import software.amazon.awssdk.services.dynamodb.model.Put;
import software.amazon.awssdk.services.dynamodb.model.QueryRequest;
import software.amazon.awssdk.services.dynamodb.model.TransactWriteItem;
import software.amazon.awssdk.services.dynamodb.model.TransactWriteItemsRequest;
import software.amazon.awssdk.services.dynamodb.model.TransactionCanceledException;

import java.util.*;
import java.util.function.Function;

/** Python-compatible single-table storage. The caller owns the SDK client and its configuration. */
public final class DynamoStore implements DocumentStore {
    private static final int MAX_ATTEMPTS = 6;
    private final DynamoDbClient client;
    private final String table;

    public DynamoStore(DynamoDbClient client, String table) {
        this.client = Objects.requireNonNull(client);
        if (table == null || table.isBlank()) throw new IllegalArgumentException("Missing table");
        this.table = table;
    }

    private static Map<String, AttributeValue> keyFields(Key key) {
        return Map.of("collection", AttributeValue.fromS(key.collection()), "id", AttributeValue.fromS(key.id()));
    }

    private static Document decode(Map<String, AttributeValue> item) {
        var key = new Key(item.get("collection").s(), item.get("id").s());
        return new Document(key, Long.parseLong(item.get("revision").n()), item.get("document").s());
    }

    @Override
    public Optional<Document> read(Key key) {
        var item = client.getItem(GetItemRequest.builder().tableName(table)
                .key(keyFields(key)).consistentRead(true).build()).item();
        return item.isEmpty() ? Optional.empty() : Optional.of(decode(item));
    }

    @Override
    public List<Document> list(String collection) {
        var query = QueryRequest.builder().tableName(table).consistentRead(true)
                .keyConditionExpression("#c = :c").expressionAttributeNames(Map.of("#c", "collection"))
                .expressionAttributeValues(Map.of(":c", AttributeValue.fromS(DocumentStore.validateName(collection))))
                .build();
        var result = new ArrayList<Document>();
        for (var page : client.queryPaginator(query)) {
            for (var item : page.items()) result.add(decode(item));
        }
        return List.copyOf(result);
    }

    /** A conflict reruns the callback against a fresh snapshot. Keep external side effects outside it. */
    @Override
    public <T> T atomic(Function<Transaction, T> work) {
        for (int attempt = 1; ; attempt++) {
            var tx = new BufferedTransaction(this::read);
            T result = work.apply(tx);
            if (tx.writes().isEmpty()) return result;

            // Each key can occur only once in a DynamoDB transaction. Put checks its own
            // revision. Other reads (including absent items) get standalone conditions.
            var actions = new ArrayList<TransactWriteItem>();
            tx.reads().forEach((key, prior) -> actions.add(action(key, prior, tx.writes().get(key))));
            try {
                client.transactWriteItems(TransactWriteItemsRequest.builder().transactItems(actions).build());
                return result;
            } catch (TransactionCanceledException e) {
                if (attempt == MAX_ATTEMPTS || !conflictOnly(e)) throw e;
                try {
                    Thread.sleep(10L << (attempt - 1));
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException("Interrupted during transaction retry", interrupted);
                }
            }
        }
    }

    private static boolean conflictOnly(TransactionCanceledException failure) {
        boolean conflict = false;
        for (var reason : failure.cancellationReasons()) {
            if ("None".equals(reason.code())) continue;
            if (!"ConditionalCheckFailed".equals(reason.code()) && !"TransactionConflict".equals(reason.code())) {
                return false;
            }
            conflict = true;
        }
        return conflict;
    }

    private TransactWriteItem action(Key key, Optional<Document> prior, String json) {
        long revision = prior.map(Document::revision).orElse(0L);
        String condition = prior.isPresent() ? "#revision = :rev" : "attribute_not_exists(#id)";
        var names = prior.isPresent() ? Map.of("#revision", "revision") : Map.of("#id", "id");
        var values = Map.of(":rev", AttributeValue.fromN(Long.toString(revision)));
        if (json == null) {
            var check = ConditionCheck.builder().tableName(table).key(keyFields(key))
                    .conditionExpression(condition).expressionAttributeNames(names);
            if (prior.isPresent()) check.expressionAttributeValues(values);
            return TransactWriteItem.builder().conditionCheck(check.build()).build();
        }
        var item = new HashMap<>(keyFields(key));
        item.put("revision", AttributeValue.fromN(Long.toString(Math.incrementExact(revision))));
        item.put("document", AttributeValue.fromS(json));
        var put = Put.builder().tableName(table).item(item)
                .conditionExpression(condition).expressionAttributeNames(names);
        if (prior.isPresent()) put.expressionAttributeValues(values);
        return TransactWriteItem.builder().put(put.build()).build();
    }
}
