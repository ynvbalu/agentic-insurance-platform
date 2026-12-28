package io.github.ynvbalu.claims.core.storage;

import org.sqlite.SQLiteConfig;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermissions;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.function.Function;

/** Java-only database under an explicit local directory. Never opens the Python demo database. */
public final class SqliteStore implements DocumentStore {
    private final String url;
    private final SQLiteConfig config = new SQLiteConfig();

    public SqliteStore(Path directory) throws IOException {
        var root = Files.createDirectories(directory,
                PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------"))).toRealPath();
        var database = root.resolve("claims-java.sqlite3");
        if (Files.exists(database, LinkOption.NOFOLLOW_LINKS)
                && !Files.isRegularFile(database, LinkOption.NOFOLLOW_LINKS)) {
            throw new IOException("Expected a regular SQLite database");
        }
        url = "jdbc:sqlite:" + database.toUri().toASCIIString();
        config.setBusyTimeout(30_000);
        config.setTransactionMode(SQLiteConfig.TransactionMode.IMMEDIATE);
        try (var connection = open(); var statement = connection.createStatement()) {
            statement.execute("PRAGMA journal_mode=WAL");
            statement.execute("""
                    CREATE TABLE IF NOT EXISTS documents (
                        collection TEXT NOT NULL, id TEXT NOT NULL,
                        revision INTEGER NOT NULL CHECK(revision > 0), document TEXT NOT NULL,
                        PRIMARY KEY(collection, id))
                    """);
        } catch (SQLException e) {
            throw new IOException("Cannot initialize SQLite", e);
        }
    }

    private Connection open() throws SQLException {
        return DriverManager.getConnection(url, config.toProperties());
    }

    private static Optional<Document> fetch(Connection connection, Key key) {
        try (var statement = connection.prepareStatement(
                "SELECT revision, document FROM documents WHERE collection = ? AND id = ?")) {
            statement.setString(1, key.collection());
            statement.setString(2, key.id());
            try (var rows = statement.executeQuery()) {
                return rows.next() ? Optional.of(new Document(key, rows.getLong(1), rows.getString(2)))
                        : Optional.empty();
            }
        } catch (SQLException e) {
            throw new IllegalStateException("Cannot read document", e);
        }
    }

    @Override
    public Optional<Document> read(Key key) {
        try (var connection = open()) {
            return fetch(connection, key);
        } catch (SQLException e) {
            throw new IllegalStateException("Cannot open database", e);
        }
    }

    @Override
    public List<Document> list(String collection) {
        DocumentStore.validateName(collection);
        try (var connection = open(); var statement = connection.prepareStatement(
                "SELECT id, revision, document FROM documents WHERE collection = ? ORDER BY id")) {
            statement.setString(1, collection);
            var results = new ArrayList<Document>();
            try (var rows = statement.executeQuery()) {
                while (rows.next()) {
                    results.add(new Document(new Key(collection, rows.getString(1)), rows.getLong(2), rows.getString(3)));
                }
            }
            return List.copyOf(results);
        } catch (SQLException e) {
            throw new IllegalStateException("Cannot list documents", e);
        }
    }

    @Override
    public <T> T atomic(Function<Transaction, T> work) {
        try (var connection = open()) {
            // BEGIN IMMEDIATE reserves the writer before the first read, across JVMs.
            connection.setAutoCommit(false);
            try {
                var tx = new BufferedTransaction(key -> fetch(connection, key));
                T result = work.apply(tx);
                commitWrites(connection, tx);
                connection.commit();
                return result;
            } catch (SQLException | RuntimeException | Error failure) {
                try {
                    connection.rollback();
                } catch (SQLException rollback) {
                    failure.addSuppressed(rollback);
                }
                throw failure;
            }
        } catch (SQLException e) {
            throw new IllegalStateException("SQLite transaction failed", e);
        }
    }

    private static void commitWrites(Connection connection, BufferedTransaction tx) throws SQLException {
        try (var statement = connection.prepareStatement("""
                INSERT INTO documents (collection, id, revision, document) VALUES (?, ?, ?, ?)
                ON CONFLICT(collection, id) DO UPDATE SET
                    revision = excluded.revision, document = excluded.document
                WHERE documents.revision = ?
                """)) {
            for (var write : tx.writes().entrySet()) {
                var key = write.getKey();
                long revision = tx.reads().get(key).map(Document::revision).orElse(0L);
                statement.setString(1, key.collection());
                statement.setString(2, key.id());
                statement.setLong(3, Math.incrementExact(revision));
                statement.setString(4, write.getValue());
                statement.setLong(5, revision);
                if (statement.executeUpdate() != 1) throw new Conflict();
            }
        }
    }
}
