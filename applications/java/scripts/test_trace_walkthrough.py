"""Negative controls for the offline Java OTLP receiver. Never log captured bytes."""

import unittest

import httpx
from opentelemetry.proto.trace.v1.trace_pb2 import Span
from trace_walkthrough import audited_batches, fields, receiver


class TracePrivacyTest(unittest.TestCase):
    def test_every_attempt_is_inspected_before_grouping_retries(self):
        for raw in (b"canary-owner", b"sample.WEBP", b"private-id", b"Bearer example"):
            with self.subTest():
                with self.assertRaisesRegex(AssertionError, "Private marker") as error:
                    audited_batches([b"safe", raw], True, (b"private-id",))
                self.assertNotIn(raw.decode(), str(error.exception))

    def test_only_one_retry_per_failed_batch_and_none_on_success(self):
        self.assertEqual(len(audited_batches([b"a", b"b", b"b", b"a"], True)), 2)
        for batches, outage in (
            ([], False),
            ([b"a", b"a"], False),
            ([b"a", b"a", b"b"], True),
            ([b"a"] * 3, True),
        ):
            with self.assertRaises(AssertionError):
                audited_batches(batches, outage)

    def test_rejects_unknown_and_duplicate_attributes_without_a_marker(self):
        for key in ("customer", "langfuse.environment"):
            span = Span()
            span.attributes.add(key="langfuse.environment").value.string_value = "local"
            span.attributes.add(key=key).value.string_value = "unexpected"
            with self.assertRaisesRegex(AssertionError, "Unexpected or duplicate"):
                fields(span)

    def test_receiver_flags_private_headers_even_if_sender_ignores_http_error(self):
        batches = []
        with (
            self.assertRaisesRegex(AssertionError, "private header"),
            receiver(batches) as port,
            httpx.Client(trust_env=False) as client,
        ):
            for header in (
                "Authorization",
                "Cookie",
                "langfuse-project-id",
                "baggage",
                "X-Test",
            ):
                response = client.post(
                    f"http://127.0.0.1:{port}/v1/traces",
                    headers={
                        "Content-Type": "application/x-protobuf",
                        header: "CANARY" if header == "X-Test" else "fixture",
                    },
                    content=b"test",
                )
                self.assertEqual(response.status_code, 400)
        self.assertFalse(batches)
