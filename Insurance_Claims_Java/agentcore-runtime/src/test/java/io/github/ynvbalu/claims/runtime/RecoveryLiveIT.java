package io.github.ynvbalu.claims.runtime;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Path;

@EnabledIfEnvironmentVariable(named = "CLAIMS_MISTRAL_RECOVERY_LIVE", matches = "true")
class RecoveryLiveIT {
    @Test
    void completeAfterRestartAndReplayWithoutModelAccess(@TempDir Path directory) throws Exception {
        DurableTurnsTest.restart(directory, true);
    }
}
