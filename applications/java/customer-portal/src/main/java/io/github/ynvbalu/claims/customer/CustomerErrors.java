package io.github.ynvbalu.claims.customer;

import io.github.ynvbalu.claims.core.ClaimTrace.Reason;
import io.github.ynvbalu.claims.customer.CustomerController.Failure;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.multipart.MaxUploadSizeExceededException;

import java.util.Map;

// Multipart parsing can fail before Spring selects a controller.
@RestControllerAdvice
final class CustomerErrors {
    @ExceptionHandler(MaxUploadSizeExceededException.class)
    ResponseEntity<?> tooLarge() {
        return failed(new Failure(413, Reason.PHOTO_TOO_LARGE, "Photo exceeds the 10 MB limit"));
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ResponseEntity<?> malformed() {
        return failed(new Failure(422, Reason.INVALID_REQUEST, "Invalid request"));
    }

    @ExceptionHandler(Failure.class)
    ResponseEntity<?> failed(Failure error) {
        error.record("customer.request");
        return ResponseEntity.status(error.status).body(Map.of("detail", error.getMessage()));
    }
}
