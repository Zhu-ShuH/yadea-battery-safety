import io
import json
import os
import unittest
from unittest.mock import patch

from battery_demo.insights import MODEL_TIMEOUT_SECONDS, build_transport, explain


def example_evidence():
    return {
        "battery_id": "private-battery",
        "model": "private-model",
        "batch": "private-batch",
        "firmware": "private-firmware",
        "customer": {"phone": "private-customer"},
        "cause": "charge_dual_signal",
        "severity": "red",
        "mode": "charging",
        "trigger": {
            "window_index": 17,
            "slope": 1.43,
            "spread": 88.22,
            "temp_max": 44.7,
            "valid_count": 20,
            "slope_limit": 0.75,
            "spread_limit": 40.0,
            "red_slope_limit": 1.2,
            "red_spread_limit": 70.0,
            "rule_version": "private-rule",
        },
        "windows": [{"temp_max": 44.7, "timestamp": "private-time"}],
    }


def valid_selection():
    return {
        "hypothesis_ids": ["cell-variation", "thermal-context"],
        "check_ids": ["professional-assessment"],
        "citation_ids": ["demo-review-sop", "miit-assessment"],
    }


class TestInsights(unittest.TestCase):
    def setUp(self):
        # Isolate Python lookups without clearing the Windows process environment.
        # Restoring an empty injected Git config value via putenv deletes it on Windows.
        environment = patch.object(os, "environ", {**os.environ, "BATTERY_MODEL_URL": ""})
        environment.start()
        self.addCleanup(environment.stop)

    def test_offline_uses_trigger_facts_with_severity_specific_rule_limits(self):
        result = explain(example_evidence())

        self.assertEqual((result["mode"], result["reason"]), ("rules", "offline"))
        self.assertIn("1.43 °C/min", result["facts"][0])
        self.assertIn("1.20 °C/min", result["facts"][0])
        self.assertIn("88.22 mV", result["facts"][1])
        self.assertIn("70.00 mV", result["facts"][1])
        self.assertTrue(result["hypotheses"])
        self.assertIn("miit-assessment", {citation["id"] for citation in result["citations"]})

    def test_cloud_selects_known_cited_items_and_gets_no_identifiers(self):
        def transport(payload, timeout):
            self.assertEqual(timeout, MODEL_TIMEOUT_SECONDS)
            self.assertEqual(payload["schema_version"], "battery.insight.v1")
            self.assertNotIn("private-", json.dumps(payload))
            self.assertEqual(payload["evidence"]["measurements"]["slope"], 1.43)
            return valid_selection()

        result = explain(example_evidence(), transport)

        self.assertEqual(result["mode"], "cloud")
        self.assertEqual(result["facts"], explain(example_evidence())["facts"])
        self.assertIn("电压", result["hypotheses"][0])
        self.assertEqual(
            [citation["id"] for citation in result["citations"]],
            ["demo-review-sop", "miit-assessment"],
        )

    def test_bad_model_responses_return_the_complete_rules_result(self):
        no_citations = valid_selection()
        del no_citations["citation_ids"]
        unrelated_citations = {**valid_selection(), "citation_ids": ["gb43854"]}
        fabricated_citation = {**valid_selection(), "citation_ids": ["https://unknown.invalid"]}
        generated_facts = {**valid_selection(), "facts": ["伪造的数据"]}
        duplicate_hypotheses = {**valid_selection(), "hypothesis_ids": ["cell-variation"] * 2}
        baseline = explain(example_evidence())

        for response in (None, [], {}, no_citations, unrelated_citations, fabricated_citation,
                         generated_facts, duplicate_hypotheses):
            with self.subTest(response=response):
                result = explain(example_evidence(), lambda payload, timeout: response)
                self.assertEqual(
                    (result["mode"], result["reason"]), ("rules", "invalid_response")
                )
                for key in ("facts", "hypotheses", "checks", "citations"):
                    self.assertEqual(result[key], baseline[key])

    def test_timeout_or_transport_error_returns_safe_fallback(self):
        def fail_with(error):
            def transport(payload, timeout):
                raise error
            return transport

        failures = (
            (TimeoutError("secret value that should never surface"), "timeout"),
            (RuntimeError("secret value that should never surface"), "unavailable"),
        )
        for error, reason in failures:
            with self.subTest(reason=reason):
                result = explain(example_evidence(), fail_with(error))
                self.assertEqual((result["mode"], result["reason"]), ("rules", reason))
                self.assertNotIn("secret value", json.dumps(result, ensure_ascii=False))

    def test_missing_or_invalid_measurements_keep_the_data_quality_path(self):
        result = explain({
            "mode": "charge",
            "cause": "insufficient_telemetry",
            "trigger": {"slope": float("nan"), "spread": True, "valid_count": 0},
        })

        self.assertEqual(result["facts"], ["触发窗口包含 0 个有效采样点。"])
        self.assertIn("缺失", result["checks"][0])
        self.assertNotIn("NaN", json.dumps(result))

    def test_custom_https_request_uses_token_only_in_header(self):
        with (
            patch.dict(os.environ, {
                "BATTERY_MODEL_URL": "https://example.invalid/contest-webhook",
                "BATTERY_MODEL_TOKEN": "mock-private-token",
            }),
            patch("battery_demo.insights.build_opener") as build_opener,
        ):
            open_request = build_opener.return_value.open
            body = json.dumps(valid_selection()).encode("utf-8")
            open_request.return_value = io.BytesIO(body)
            result = explain(example_evidence())

        request = open_request.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.invalid/contest-webhook")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer mock-private-token")
        self.assertNotIn("mock-private-token", request.data.decode("utf-8"))
        self.assertNotIn("mock-private-token", json.dumps(result))
        self.assertEqual(result["mode"], "cloud")

    def test_yadea_compatible_chat_sends_anonymous_evidence_and_explicit_auth(self):
        endpoint = "https://example.invalid/supplier/analysis"
        transport = build_transport(endpoint, "chat_completions", "test-model", "test-token")
        response = {"choices": [{"message": {"content": json.dumps(valid_selection())}}]}
        with patch("battery_demo.insights.build_opener") as build_opener:
            open_request = build_opener.return_value.open
            open_request.return_value = io.BytesIO(json.dumps(response).encode("utf-8"))
            result = explain(example_evidence(), transport, use_environment=False)

        request = open_request.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(request.full_url, endpoint)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(body["model"], "test-model")
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("citation_ids", body["messages"][0]["content"])
        self.assertEqual(body["messages"][1]["role"], "user")
        self.assertNotIn("private-", body["messages"][1]["content"])
        self.assertNotIn("test-token", request.data.decode("utf-8"))
        self.assertEqual(result["mode"], "cloud")

    def test_chat_direct_object_malformed_envelope_and_explicit_no_token(self):
        transport = build_transport(
            "https://example.invalid/analysis", "chat_completions", "test-model", None
        )
        responses = (
            ({"choices": [{"message": {"content": valid_selection()}}]}, "model"),
            ({"choices": [{"message": {"content": "bad JSON"}}]}, "invalid_response"),
            ({"choices": []}, "invalid_response"),
        )
        for response, reason in responses:
            with (
                self.subTest(reason=reason),
                patch.dict(os.environ, {"BATTERY_MODEL_TOKEN": "unused-env-token"}),
                patch("battery_demo.insights.build_opener") as build_opener,
            ):
                open_request = build_opener.return_value.open
                open_request.return_value = io.BytesIO(json.dumps(response).encode("utf-8"))
                result = explain(example_evidence(), transport, use_environment=False)
                self.assertEqual(result["reason"], reason)
                self.assertIsNone(open_request.call_args.args[0].get_header("Authorization"))

    def test_cleared_model_config_does_not_fall_back_to_environment(self):
        with (
            patch.dict(os.environ, {"BATTERY_MODEL_URL": "https://example.invalid/"}),
            patch("battery_demo.insights.build_opener") as build_opener,
        ):
            result = explain(example_evidence(), use_environment=False)

        build_opener.assert_not_called()
        self.assertEqual((result["mode"], result["reason"]), ("rules", "offline"))

    def test_non_https_webhook_uses_rules_without_network(self):
        with (
            patch.dict(os.environ, {"BATTERY_MODEL_URL": "http://example.invalid/"}),
            patch("battery_demo.insights.build_opener") as build_opener,
        ):
            result = explain(example_evidence())

        build_opener.assert_not_called()
        self.assertEqual((result["mode"], result["reason"]), ("rules", "unavailable"))


if __name__ == "__main__":
    unittest.main()
