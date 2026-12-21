import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, QRect

from app import hotkey_spec_to_pynput, normalize_hotkey_spec
from codex_session import CodexPool
from window_snap import map_physical_rect_to_logical, pick_hover_target_rect


class QuickCaptureTests(unittest.TestCase):
    def test_global_keys(self):
        for i in range(1, 13):
            self.assertEqual(hotkey_spec_to_pynput(f"F{i}"), f"<f{i}>")
        for key in ("F13", "1", "Q"):
            with self.assertRaises(ValueError):
                normalize_hotkey_spec(key)

    def test_window_order_scale_and_desktop(self):
        target = map_physical_rect_to_logical(
            (-1600, 150, -1200, 450), (-1500, 0, 0, 900), (1000, 600))
        self.assertEqual(target, QRect(0, 100, 200, 200))
        desktop = QRect(0, 0, 1000, 600)
        windows = [target, QRect(0, 0, 600, 600)]
        self.assertEqual(pick_hover_target_rect(QPoint(50, 150), windows, desktop), (target, False))
        self.assertEqual(pick_hover_target_rect(QPoint(850, 150), windows, desktop), (desktop, True))

    def setUp(self):
        self.pool = CodexPool()
        self.addCleanup(self.pool.shutdown)
        self.worker = Mock(_cancelled=False, request_id=7)
        self.worker._get_lang.return_value = "en"
        self.env = os.environ.copy()
        self.env["CODEX_HOME"] = tempfile.gettempdir() + "/quickask-mock-only"
        self.calls = []
        start = subprocess.Popen

        def spawn(cmd, **kwargs):
            proc = start([sys.executable, "-u", "-c", SERVER], **kwargs)
            self.calls.append(proc)
            return proc

        patcher = patch("codex_session.subprocess.Popen", side_effect=spawn)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.send = Mock(wraps=self.pool._send)
        self.pool._send = self.send

    def ask(self, sid="one", history=None, prompt="hello", model="m"):
        state = sid, "same-context", history or [], prompt, "increment"
        self.pool.run(self.worker, "codex", self.env, {}, prompt, [], model, {}, state)

    def methods(self, name):
        return [c.args[1] for c in self.send.call_args_list if c.args[0] == name]

    def test_subscription_only(self):
        self.env["MOCK_AUTH"] = "apiKey"
        with self.assertRaisesRegex(PermissionError, "ChatGPT"):
            self.ask()
        self.assertFalse(self.methods("turn/start"))

    def test_stream_once(self):
        self.pool.warm("codex", self.env, {}, "m")
        self.assertTrue(self.pool.ready.is_set())
        self.ask()
        self.worker.delta_received.emit.assert_called_once_with(7, "hi")
        self.assertEqual(self.methods("thread/start")[0]["sandbox"], "read-only")
        self.assertEqual(self.methods("turn/start")[0]["threadId"], "t1")

    def test_reuse_and_divergence(self):
        hist = [{"role": "user", "text": "hello"}, {"role": "assistant", "text": "hi"}]
        self.ask()
        self.ask("other")
        self.ask(history=hist)
        self.assertTrue(self.worker.codex_metrics["reused"])
        self.ask(history=hist)
        self.assertFalse(self.worker.codex_metrics["reused"])
        self.ask(history=hist, model="changed")
        self.assertFalse(self.worker.codex_metrics["reused"])
        self.pool.forget("one")
        with self.pool.lock:
            self.pool._forget_deleted()
            self.assertNotIn("one", self.pool.sessions)
        self.pool.forget()
        with self.pool.lock:
            self.pool._forget_deleted()
            self.assertFalse(self.pool.sessions)
        self.assertEqual(len(self.calls), 1)
        turns = self.methods("turn/start")
        self.assertEqual(turns[0]["threadId"], turns[2]["threadId"])
        self.assertEqual(turns[2]["input"][-1]["text"], "increment")
        self.assertNotEqual(turns[1]["threadId"], turns[2]["threadId"])

    def test_cancel_while_authenticating(self):
        self.env["MOCK_DELAY"] = "1"
        timer = threading.Timer(.2, lambda: setattr(self.worker, "_cancelled", True))
        timer.start()
        thread = threading.Thread(target=self.ask)
        thread.start()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.methods("turn/start"))
        self.assertIsNone(self.pool.proc)

    def test_cancel_before_turn_id(self):
        self.worker.delta_received.emit.side_effect = lambda *_: setattr(self.worker, "_cancelled", True)
        self.ask(prompt="cancel")
        self.assertEqual(len(self.methods("turn/interrupt")), 1)
        self.assertFalse(self.pool.sessions)
        self.worker._cancelled = False
        self.worker.delta_received.emit.reset_mock(side_effect=True)
        self.ask()
        self.worker.delta_received.emit.assert_called_once_with(7, "hi")
        self.assertEqual(len(self.calls), 1)

    def test_cache_restart_and_idle(self):
        for force in (False, False, True):
            self.assertEqual(self.pool.scan("codex", self.env, {}, force), ["m"])
        self.assertEqual(len(self.methods("model/list")), 2)
        self.assertEqual(len(self.methods("account/read")), 1)
        self.env["HTTPS_PROXY"] = "http://localhost:1111"
        self.ask()
        self.assertEqual(len(self.calls), 2)
        self.calls[-1].kill()
        self.calls[-1].wait()
        self.ask()
        self.assertEqual(len(self.calls), 3)
        self.pool.last_used -= 1801
        self.pool._expire()
        self.assertIsNone(self.pool.proc)
        self.assertFalse(self.pool.sessions)


SERVER = r"""
import sys, json, os
count = 0
def send(**kw):
    print(json.dumps(kw), flush=True)
for line in sys.stdin:
    msg = json.loads(line)
    name, params = msg["method"], msg.get("params", {})
    if "id" not in msg:
        continue
    result = {}
    if name == "account/read":
        if os.getenv("MOCK_DELAY"):
            import time
            time.sleep(8)
        result = {"account": {"type": os.getenv("MOCK_AUTH", "chatgpt")}}
    if name == "model/list":
        result = {"data": [{"model": "m"}]}
    if name == "thread/start":
        count += 1
        result = {"thread": {"id": "t" + str(count)}}
    if name == "turn/start":
        tid = params["threadId"]
        turn = str(msg["id"])
        base = {"threadId": tid, "turnId": turn}
        send(method="item/agentMessage/delta", params=dict(base, itemId="a", delta="hi"))
        result = {"turn": {"id": turn}}
    send(id=msg["id"], result=result)
    if name == "turn/start" and params["input"][-1]["text"] != "cancel":
        send(method="item/completed", params=dict(base, item={"id":"a","type":"agentMessage","text":"hi"}))
        send(method="turn/completed", params=dict(base, turn={"id":turn,"status":"completed"}))
    if name == "turn/interrupt":
        send(method="turn/completed", params=dict(base, turn={"id":turn,"status":"interrupted"}))
        send(method="item/agentMessage/delta", params=dict(base, itemId="a", delta="stale"))
"""
