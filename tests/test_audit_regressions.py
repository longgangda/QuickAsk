"""Regression checks use disposable files, in-memory storage and local fixtures."""
import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
import agent_tools
import platform_utils
import providers
import refboard_window as board


class DataSafety(unittest.TestCase):
    def test_modified_after_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            sb = agent_tools.WorkspaceSandbox(tmp)
            for name in ("new.txt", "existing.txt"):
                path = Path(tmp, name)
                if name.startswith("existing"):
                    path.write_bytes(b"original")
                change = sb.prepare_mutation("write_file", {"path": name, "content": "generated"})
                sb.commit_mutation(name, change)
                path.write_bytes(b"user changes")
                self.assertFalse(sb.undo_manager.undo(name)["ok"])
                self.assertEqual(path.read_bytes(), b"user changes")

    def test_cleanup_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("paste_personal.png", "quickask_logo.png", "live_screen_manual.jpg", "paste_20200101_121314_123.png"):
                f = Path(tmp, name)
                f.write_bytes(b"image")
                os.utime(f, (1, 1))
            self.assertEqual(platform_utils.cleanup_old_screenshots(Path(tmp), 7), 1)
            self.assertFalse(f.exists())

    def test_failed_backup_keeps_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "config.json")
            f.write_bytes(b"{broken")
            with patch("app.os.fsync", side_effect=OSError("full")):
                cfg, _ = app.load_or_recover_config(f, interactive=False)
            self.assertIsNone(cfg)
            self.assertEqual(f.read_bytes(), b"{broken")
            self.assertIsNotNone(app.load_or_recover_config(f, interactive=False)[0])

    def test_board_replacement_guard(self):
        w = Mock(_file_dirty=True, _lang="zh")
        btn = board.QMessageBox.StandardButton
        with patch.object(board.QMessageBox, "question", side_effect=[btn.Cancel, btn.Save, btn.Discard]):
            w.save_qref_dialog.return_value = None
            for _ in range(2):
                self.assertFalse(board.RefBoardWindow.open_qref_file(w, Path("other.qref")))
            w._load_from_qref.assert_not_called()
            self.assertTrue(board.RefBoardWindow.open_qref_file(w, Path("other.qref")))


class StreamSafety(unittest.TestCase):
    def test_nonblocking_cancel(self):
        import threading
        import time
        signal = threading.Event()
        entered = threading.Event()
        w = providers.ModelStreamWorker({}, {}, request_id=1)
        response = Mock()
        response.close.side_effect = lambda: (entered.set(), signal.wait(2))
        w._active_resp = response
        try:
            start = time.monotonic()
            w.cancel()
            self.assertLess(time.monotonic() - start, 1)
            self.assertTrue(entered.wait(1))
            self.assertFalse(signal.is_set())
            w.cancel()
            response.close.assert_called_once()
        finally:
            signal.set()

    def test_incomplete_stream_rejected(self):
        for suffix, valid in [(b"", False), (b"data: {bad\n", False), (b"data: [DONE]\n", True),
                              (b'data: {"choices":[{"finish_reason":"stop"}]}\n', True)]:
            worker = providers.ConversationCompactWorker({}, "test", "test", "", request_id=2)
            with patch.object(providers, "_build_url_opener") as opener:
                opener.return_value.open.return_value = io.BytesIO(
                    b'data: {"choices":[{"delta":{"content":"half"}}]}\n' + suffix)
                worker._run_openai_compat({"model": "test"}, {"base_url": "http://localhost"})
            self.assertEqual(worker._chunks, ["half"])
            self.assertEqual(bool(worker._error), not valid)

    def test_quit_defers_until_finished(self):
        import video_pin
        pin = video_pin.VideoPin(Mock(), Mock(), {}, Mock())
        pin.player = Mock()
        pin.stop()
        pin.player.requestInterruption.assert_called_once()
        pin.player.wait.assert_not_called()
        pin.release()
        self.assertIsNone(pin.player)


class Persistence(unittest.TestCase):
    def test_summary_offsets_and_clear_failure(self):
        from history_store import HistoryStore
        with tempfile.TemporaryDirectory() as d:
            c = app.QuickAskApp.__new__(app.QuickAskApp)
            c.history_store = HistoryStore(Path(d, "history.db"))
            c.popup = Mock()
            c._active_request_id = 7
            c._compact_session_id = "test"
            payload = {"id": "test", "messages": [
                {"role": "user" if i % 2 == 0 else "assistant", "text": str(i)} for i in range(140)]}
            c._on_compaction_finished(7, payload, 140, "summary", "")
            compact = c.popup._run_js.call_args.args[1]["compaction"]
            self.assertEqual(compact["covered"], 140)
            c._on_save_session(dict(payload, compaction=compact))
            self.assertEqual(c.history_store.get_session("test")["compaction"]["covered"], 120)
            with patch.object(c.history_store, "_connect", side_effect=sqlite3.OperationalError("locked")):
                c._on_clear_sessions()
                self.assertFalse(c.popup._run_js.call_args.args[1]["ok"])
            self.assertEqual(c.history_store.clear_all(), 1)
            self.assertEqual(c.history_store.clear_all(), 0)

    def test_board_ignores_old_download(self):
        w = Mock(_board_generation=1, _closing=False, _web_fetch_workers=[])
        with patch.object(board, "_WebImageFetchWorker") as factory:
            board.RefBoardWindow._on_web_image_dropped(w, ["image"], "", None)
            callback = factory.return_value.fetched.connect.call_args.args[0]
            w.all_image_items.return_value = []
            board.RefBoardWindow.clear_board(w)
            callback(b"image", None)
            w.add_image_from_bytes.assert_not_called()


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "Requires offscreen Qt")
class HistoryUI(unittest.TestCase):
    def test_history_not_reinserted_after_delete_or_clear(self):
        from ui_popup import QuickAskPopup
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtTest import QTest
        global _qt_app
        _qt_app = QApplication.instance() or QApplication(["test"])
        with patch.object(QuickAskPopup, "check_network_async"):
            popup = QuickAskPopup(app.build_default_config("zh"))
            saved, deleted, cleared = [], [], []
            popup.save_session_requested.connect(saved.append)
            popup.delete_session_requested.connect(deleted.append)
            popup.clear_sessions_requested.connect(lambda: cleared.append(True))
            try:
                popup.show()
                for _ in range(150):
                    QTest.qWait(100)
                    if popup._web_ready:
                        break
                self.assertTrue(popup._web_ready)
                def js(script):
                    result = []
                    popup.web.page().runJavaScript(script, result.append)
                    for _ in range(100):
                        QTest.qWait(30)
                        if result:
                            return result[0]
                    self.fail("WebEngine timed out")
                load = """
                  QuickAskUI.onHistoryLoaded({id:'a',messages:[{role:'user',text:'hello'}]});
                  QuickAskUI.onHistoryList({items:[{id:'a',title:'hello',updated_at:1}]});
                """
                self.assertEqual(js(load + """
                  document.querySelector('.history-item-del').click();
                  document.querySelector('.history-item-del').click();
                  QuickAskUI.onPopupHidden();
                  QuickAskUI.onHistoryDeleted({ok:true,id:'a'});
                  QuickAskUI.onPopupHidden();
                  historyList.querySelectorAll('.history-item').length
                """), 0)
                self.assertEqual(deleted, ['a'])
                self.assertEqual(saved, [])
                self.assertEqual(js(load + """
                  btnHistoryClear.click(); btnHistoryClear.click();
                  QuickAskUI.onHistoryCleared({ok:false});
                  QuickAskUI.onPopupHidden();
                  historyList.querySelectorAll('.history-item').length
                """), 1)
                self.assertEqual(saved[-1]["id"], "a")
                saved.clear()
                js("""
                  btnHistoryClear.click(); btnHistoryClear.click();
                  QuickAskUI.onHistoryCleared({ok:true});
                  QuickAskUI.onPopupHidden();
                """)
                QTest.qWait(100)
                self.assertEqual(cleared, [True, True])
                self.assertEqual(saved, [])
                self.assertEqual(js("""
                  QuickAskUI.onHistoryLoaded({id:'b',messages:[{role:'user',text:'pick'},
                    {role:'assistant',text:'answer',choiceCards:[{status:'submitted',id:'a',
                      questions:[{question:'Pick'}],answers:[{question:'Pick',selected:['blue']}]},
                      {status:'skipped',id:'b',questions:[{question:'Skip'}]}]}]});
                  document.querySelectorAll('.qa-choice-summary').length
                """), 2)
                self.assertTrue(js("document.querySelector('.qa-choice-summary').textContent.includes('blue')"))
            finally:
                popup.close()
                popup.deleteLater()
                _qt_app.processEvents()


class RestoredState(unittest.TestCase):
    def test_choice_cards_round_trip(self):
        from history_store import HistoryStore
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(Path(tmp, "session.db"))
            cards = [dict(id=s, status=s, mode="tool", call_id="do-not-resume",
                          questions=[{"question": "Color?", "options": ["green", "blue"]}],
                          answers=[{"selected": ["blue"]}]) for s in ("submitted", "skipped", "pending")]
            self.assertTrue(store.upsert_session("s", [{"role": "user", "text": "pick"},
                                                        {"role": "assistant", "text": "", "choiceCards": cards}]))
            restored = store.get_session("s")["messages"][1]["choiceCards"]
            self.assertEqual([c["status"] for c in restored], ["submitted", "skipped"])
            self.assertNotIn("call_id", restored[0])
            self.assertEqual(restored[0]["answers"][0]["selected"], ["blue"])

    def test_episode_retries_and_pause(self):
        from video_pin import _EpisodePlayback
        page = Mock()
        transition = _EpisodePlayback(False)
        for i in range(16):
            result = transition.check(page, True, 0, i)
        self.assertEqual(result, "failed")
        self.assertEqual(page.evaluate.call_count, 3)
        transition = _EpisodePlayback(True)
        transition.check(page, False, 0, 0)
        self.assertIn(".pause()", page.evaluate.call_args.args[0])
        self.assertEqual(transition.check(page, True, 0, 13), "done")
        transition = _EpisodePlayback(False)
        transition.check(page, False, 0, 0)
        self.assertEqual(transition.check(page, False, 8, 16), "done")
        transition = _EpisodePlayback(False)
        transition.check(page, False, 0, 0)
        self.assertEqual(transition.check(page, True, 1, 16), "watch")
        self.assertEqual(transition.attempts, 1)
        self.assertEqual(transition.check(page, False, 2, 17), "done")

    def test_packaging_version(self):
        import runpy
        import updater
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(runpy.run_path(str(root / "updater.py"))["APP_VERSION"], updater.APP_VERSION)
        self.assertIn("releases/latest", (root / "README_zh.md").read_text(encoding="utf8"))
