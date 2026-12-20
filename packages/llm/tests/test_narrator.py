"""Адаптер модели: отключение по умолчанию, заготовки по очереди, фильтр полезной нагрузки и HTTP."""

import http.server
import json
import threading
import unittest

from packages.llm.narrator import (
    DisabledNarrator,
    HttpNarrator,
    InvalidModelResponse,
    ModelDisabled,
    ModelPayloadError,
    ModelTimeout,
    ProviderError,
    ScriptedNarrator,
    build_payload,
    validate_payload,
)

FACTS = {"current_m": 36000, "previous_m": 31000, "change_m": 5000}


class _CapturingServer(http.server.HTTPServer):
    def __init__(self, address):
        super().__init__(address, _Handler)
        self.body = None
        self.authorization = None


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.server.body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.authorization = self.headers.get("Authorization")
        response = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"template": "increase", "fact_keys": ["current_m", "previous_m", "change_m"]}
                        )
                    }
                }
            ],
            "usage": {"completion_tokens": 12, "cost": 0.001},
        }
        payload = json.dumps(response).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class DisabledNarratorTests(unittest.TestCase):
    def test_complete_raises_model_disabled(self):
        with self.assertRaises(ModelDisabled):
            DisabledNarrator().complete(build_payload(FACTS), max_tokens=500, timeout_s=20.0)


class ScriptedNarratorTests(unittest.TestCase):
    def test_plans_are_returned_in_order(self):
        narrator = ScriptedNarrator(
            [
                {"kind": "plan", "plan": {"template": "increase", "fact_keys": ["current_m", "change_m"]}},
                {"kind": "plan", "plan": {"template": "increase", "fact_keys": ["current_m", "previous_m", "change_m"], "evidence": {"change_m": ["demo:1"]}}},
            ]
        )
        first = narrator.complete(build_payload(FACTS), max_tokens=500, timeout_s=20.0)
        self.assertEqual(first.template, "increase")
        self.assertEqual(first.fact_keys, ["current_m", "change_m"])
        self.assertEqual(first.model_version, "scripted@1")
        self.assertGreaterEqual(first.output_tokens, 1)
        second = narrator.complete(build_payload(FACTS), max_tokens=500, timeout_s=20.0)
        self.assertEqual(second.evidence, {"change_m": ["demo:1"]})
        self.assertEqual(narrator.remaining, 0)

    def test_exhausted_queue_is_provider_error(self):
        narrator = ScriptedNarrator([])
        with self.assertRaises(ProviderError):
            narrator.complete(build_payload(FACTS), max_tokens=500, timeout_s=20.0)

    def test_timeout_provider_error_and_format_errors(self):
        timeout = ScriptedNarrator([{"kind": "timeout", "delay_s": 30}])
        with self.assertRaises(ModelTimeout):
            timeout.complete(build_payload(FACTS), max_tokens=500, timeout_s=20.0)
        failure = ScriptedNarrator([{"kind": "provider_error", "retryable": True}])
        with self.assertRaises(ProviderError) as raised:
            failure.complete(build_payload(FACTS), max_tokens=500, timeout_s=20.0)
        self.assertTrue(raised.exception.retryable)
        for kind in ("invalid_format", "truncated"):
            with self.subTest(kind=kind):
                narrator = ScriptedNarrator([{"kind": kind, "output_tokens": 500}])
                with self.assertRaises(InvalidModelResponse):
                    narrator.complete(build_payload(FACTS), max_tokens=500, timeout_s=20.0)


class PayloadTests(unittest.TestCase):
    def test_clean_payload_validates(self):
        self.assertEqual(validate_payload(build_payload(FACTS)), [])

    def test_unknown_fact_key_is_rejected(self):
        payload = {"facts": {**FACTS, "hallucinated_m": 1}, "templates": ["increase", "decrease"]}
        self.assertIn("hallucinated_m", validate_payload(payload))

    def test_forbidden_fields_are_rejected(self):
        payload = {"facts": {"user_id": "demo-user", "name": "Парк Горького"}, "templates": ["increase"]}
        problems = validate_payload(payload)
        self.assertIn("user_id", problems)
        self.assertIn("name", problems)

    def test_extra_top_level_key_is_rejected(self):
        payload = {"facts": {"current_m": 1}, "coordinates": {"lat": 55.7, "lon": 37.6}}
        problems = validate_payload(payload)
        self.assertIn("coordinates", problems)

    def test_invalid_template_is_rejected(self):
        payload = {"facts": FACTS, "templates": ["neutral"]}
        self.assertIn("templates", validate_payload(payload))


class HttpNarratorTests(unittest.TestCase):
    def test_disabled_by_default(self):
        self.assertIsNone(HttpNarrator.from_env({}))
        self.assertIsNone(HttpNarrator.from_env({"RUNPILOT_LLM_PROVIDER": "openai"}))

    def test_enabled_when_all_env_set(self):
        narrator = HttpNarrator.from_env(
            {
                "RUNPILOT_LLM_PROVIDER": "openai",
                "RUNPILOT_LLM_MODEL": "gpt-test",
                "RUNPILOT_LLM_API_KEY": "secret",
                "RUNPILOT_LLM_BASE_URL": "http://localhost:1",
            }
        )
        self.assertIsNotNone(narrator)

    def test_forbidden_payload_is_not_sent(self):
        narrator = HttpNarrator(provider="openai", model="m", api_key="k", base_url="http://localhost:1")
        with self.assertRaises(ModelPayloadError):
            narrator.complete({"facts": {"user_id": "demo-user"}, "templates": ["increase"]}, max_tokens=500, timeout_s=5.0)

    def test_sends_request_and_parses_plan(self):
        server = _CapturingServer(("127.0.0.1", 0))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            narrator = HttpNarrator(
                provider="openai",
                model="gpt-test",
                api_key="secret",
                base_url=f"http://127.0.0.1:{server.server_address[1]}",
            )
            plan = narrator.complete(build_payload(FACTS), max_tokens=500, timeout_s=5.0)
            self.assertEqual(plan.template, "increase")
            self.assertEqual(plan.fact_keys, ["current_m", "previous_m", "change_m"])
            self.assertEqual(plan.model_version, "gpt-test")
            self.assertEqual(plan.output_tokens, 12)
            self.assertEqual(plan.cost, 0.001)
            self.assertEqual(server.authorization, "Bearer secret")
            self.assertEqual(server.body["model"], "gpt-test")
            self.assertEqual(server.body["max_tokens"], 500)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
