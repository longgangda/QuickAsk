import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import app
import chatgpt_plan as plan
import providers


class TestChatGPTPlan(unittest.TestCase):
    def test_scope_and_expiry(self):
        data = dict(scope="openid", access_token="example", refresh_token="test",
                    expires_in=3600, token_type="Bearer")
        with self.assertRaises(plan.PlanError):
            plan._tokens({}, data)
        data["scope"] += " " + plan.SCOPE
        record = plan._tokens({"host": "test"}, data)
        self.assertGreater(record["expires"], time.time())
        self.assertEqual(plan._signed_out(record), {"host": "test"})

    @unittest.skipUnless(os.name == "nt", "Windows user encryption")
    def test_encrypted_roundtrip(self):
        with tempfile.TemporaryDirectory() as root, patch.object(plan, "_path", return_value=Path(root)/"vault"):
            plan._save({"access": "example-only-secret"})
            self.assertNotIn(b"example-only-secret", plan._path().read_bytes())
            self.assertEqual(plan._read()["access"], "example-only-secret")

    @patch.object(plan, "_save")
    @patch.object(plan, "_json")
    @patch.object(plan, "_read")
    def test_refresh_rotation(self, read, request, save):
        record = dict(refresh="token1", client_id="id", scope=plan.SCOPE, expires=0)
        read.return_value = record
        request.return_value = dict(access_token="test", refresh_token="token2",
                                    expires_in=3600, token_type="Bearer")
        self.assertEqual(plan.access(), "test")
        self.assertEqual(save.call_args.args[0]["refresh"], "token2")
        self.assertNotIn("scope", request.call_args.kwargs["form"])

    def test_no_fallback(self):
        cfg = {"models": [{"id": "other", "provider": "other"}],
               "providers": {"other": {"type": "openai_compat", "base_url": "http://localhost"}}}
        worker = providers.ModelStreamWorker(cfg, {"model": "chatgpt:missing"})
        self.assertEqual(worker._find_model_and_provider(), (None, None))

    def test_stream(self):
        worker = Mock(_cancelled=False, payload=dict(prompt="hello", reasoning_effort="low"), request_id=7)
        worker._get_history.return_value = [{"role": "user", "text": "old"}]
        worker._get_system_prompt.return_value = ""
        worker._usage = []
        stream = b'data: {"type":"response.output_text.delta","delta":"hi"}\n\ndata: {"type":"response.completed","response":{"usage":{"total_tokens":9}}}\n\n'
        with patch.object(plan, "_api", return_value=io.BytesIO(stream)) as send:
            plan.run(worker, "m")
            body = send.call_args.args[1]
            self.assertFalse(body["store"])
            self.assertTrue(body["stream"])
            self.assertEqual(body["reasoning"], {"effort": "low"})
            self.assertEqual(body["input"][0]["content"], "old")
            self.assertEqual(worker._usage, [{"total": 9}])
            worker.delta_received.emit.assert_called_once_with(7, "hi")
        for data in (b"data: [DONE]\n\n", b'data: {"type":"response.failed","response":{"error":{"code":"usage_limit"}}}\n\n'):
            with patch.object(plan, "_api", return_value=io.BytesIO(data)), self.assertRaises(plan.PlanError):
                plan.run(worker, "m")

    @patch.object(plan, "_metadata", return_value={"revocation_endpoint": plan.AUTH + "/revoke"})
    @patch.object(plan, "_open")
    @patch.object(plan, "_save")
    @patch.object(plan, "_read", return_value=dict(refresh="test", client_id="id", host="local"))
    def test_logout(self, read, save, request, meta):
        request.return_value.__enter__.return_value.status = 200
        plan.logout()
        save.assert_called_once_with(dict(client_id="id", host="local"))

    def test_sync_models(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = app.build_default_config("zh")
            old = json.loads(json.dumps(cfg))
            target = Mock(cfg=cfg, config_path=Path(d) / "config.json")
            rows = [dict(id="chatgpt:test", model="test", label="ChatGPT", provider="chatgpt_plan")]
            app.QuickAskApp._sync_plan_models(target, rows)
            self.assertEqual(cfg.get("default_model"), old.get("default_model"))
            self.assertEqual(providers.resolve_available_models(cfg)[-1]["model"], "test")
            app.QuickAskApp._sync_plan_models(target, [])
            self.assertNotIn("chatgpt_plan", cfg["providers"])

    @patch.object(plan, "_metadata", return_value={"jwks_uri": "local"})
    @patch.object(plan, "_json", return_value={})
    @patch.object(plan.webbrowser, "open", return_value=True)
    def test_cancel(self, browser, request, meta):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(plan.PlanError):
            plan._authorize({"host": "local"}, cancel)
        request.assert_not_called()
        browser.assert_not_called()

