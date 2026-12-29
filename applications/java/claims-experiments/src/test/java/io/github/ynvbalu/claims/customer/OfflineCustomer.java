package io.github.ynvbalu.claims.customer;

import io.github.ynvbalu.claims.core.storage.ClaimStorage;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.http.ResponseEntity;

import java.io.IOException;
import java.util.UUID;

/** Exercise Spring's actual customer routes and error mapping. Replace only the network hop. */
public final class OfflineCustomer {
    private OfflineCustomer() {}

    public interface Runtime {
        ResponseEntity<?> invoke(UUID session, byte[] body) throws IOException;
    }

    public static MockMvc connect(ClaimStorage storage, Runtime runtime) {
        var json = new com.fasterxml.jackson.databind.ObjectMapper();
        var controller = new CustomerController(storage.documents(), storage.photos(), (id, body) -> {
            var response = runtime.invoke(id, body);
            return new RuntimeClient.Response(response.getStatusCode().value(),
                    json.writeValueAsBytes(response.getBody()));
        });
        return MockMvcBuilders.standaloneSetup(controller).setControllerAdvice(new CustomerErrors()).build();
    }
}
