"""Offline tests for QuickAsk window, search and usage behavior."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import app
import providers
from history_store import HistoryStore
from ui_popup import QuickAskPopup


def stream(*chunks):
    return io.BytesIO(b''.join(b'data: ' + json.dumps(c).encode() + b'\n\n' for c in chunks) + b'data: [DONE]\n')


def models():
    cfg = app.build_default_config('zh')
    cfg['providers'] = {
        'custom': dict(type='openai_compat', base_url='https://api.deepseek.com/v1/', api_key='fake'),
        'deepseek': dict(type='openai_compat', base_url='https://api.deepseek.com.example/v1', api_key='fake'),
        'google': dict(type='gemini', api_key='fake'),
    }
    cfg['models'] = [dict(provider=k, id=k, label=k) for k in cfg['providers']]
    return cfg


class TestSearch(unittest.TestCase):
    def run_model(self, model, responses, **options):
        self.errors, self.info, self.usage, self.requests = [], [], [], []
        worker = providers.ModelStreamWorker(models(), dict(model=model, prompt='weather', web_search=True) | options, 1)
        worker.error_received.connect(lambda _, err: self.errors.append(err))
        worker.response_info.connect(lambda _, info: self.info.append(info))
        worker.usage_received.connect(lambda key, data: self.usage.append((key, data)))
        def opened(req, timeout):
            self.requests.append(req)
            return responses.pop(0)
        with patch.object(providers, '_build_url_opener') as build:
            build.return_value.open.side_effect = opened
            worker.run()
        self.assertEqual(len(responses), 0, self.errors)

    def test_search_only_uses_explicit_prompt_and_handles_final_usage(self):
        data = {'results': [{'title': 'evil', 'url': 'file:///a', 'summary': 'unsafe'},
                            {'title': 'Title', 'url': 'https://example.org', 'summary': 'Excerpt'}]}
        self.run_model('custom', [io.BytesIO(json.dumps(data).encode()),
            stream({'choices': [{'delta': {'content': 'Hello [1]'}}]},
                   {'choices': [], 'usage': {'total_tokens': 10, 'prompt_tokens': 6, 'completion_tokens': 4}})],
            selected_text='private selection', memory_text='private memory')
        self.assertFalse(self.errors)
        search, chat = self.requests
        self.assertEqual(search.full_url, 'https://api.deepseek.com/v1/tools/search')
        self.assertEqual(json.loads(search.data), {'query': 'weather', 'count': 5})
        body = json.loads(chat.data)
        self.assertTrue(body['stream_options']['include_usage'])
        self.assertNotIn('tools', body)
        self.assertIn('Excerpt', body['messages'][-1]['content'])
        self.assertEqual(self.info[0]['sources'], [{'title': 'Title', 'url': 'https://example.org'}])
        self.assertEqual(self.info[0]['usage'], dict(input=6, output=4, total=10))

    def test_empty_or_oversized_search_never_falls_back(self):
        self.run_model('custom', [io.BytesIO(b'{"results": []}')])
        self.assertIn('搜索失败', self.errors[0])
        self.assertEqual(len(self.requests), 1)
        self.run_model('custom', [], prompt='a' * 129)
        self.assertIn('搜索失败', self.errors[0])
        self.assertFalse(self.requests)

    def test_unsupported_models_and_agent_reject_search(self):
        for key, extra in [('deepseek', {}), ('missing', {}), ('custom', {'agent_mode': True})]:
            self.run_model(key, [], **extra)
            self.assertFalse(self.requests)
            self.assertIn('不支持', self.errors[0])

    def test_regular_chat_unchanged_on_custom_endpoint(self):
        self.run_model('deepseek', [stream({'choices': [{'delta': {'content': 'hello'}}]})], web_search=False)
        self.assertFalse(self.errors)
        self.assertNotIn('stream_options', json.loads(self.requests[0].data))
        self.assertEqual(self.info[0]['mode'], 'off')
        self.assertEqual(self.info[0]['usage'], {})

    def test_gemini_grounding_and_cumulative_usage(self):
        meta = {'groundingChunks': [{'web': {'title': 'A', 'uri': 'https://example.org'}}],
                'groundingSupports': [{'segment': {'text': 'Fact'}, 'groundingChunkIndices': [0]}]}
        self.run_model('google', [stream(
            {'candidates': [{'content': {'parts': [{'text': 'Fact'}]}}], 'usageMetadata': {'totalTokenCount': 6}},
            {'candidates': [{'groundingMetadata': meta}], 'usageMetadata': {'totalTokenCount': 11}},
            {'candidates': [{'groundingMetadata': meta}]})])
        self.assertFalse(self.errors)
        self.assertEqual(json.loads(self.requests[0].data)['tools'], [{'google_search': {}}])
        self.assertEqual(self.usage, [('google', {'total': 11})])
        self.assertEqual(self.info[0]['sources'], [dict(title='A', url='https://example.org', quote='Fact')])

    def test_gemini_no_evidence_and_unknown_tokens(self):
        self.run_model('google', [stream({'candidates': [{'content': {'parts': [{'text': 'Hello'}]}}]})])
        self.assertEqual(self.info[0]['mode'], 'no_sources')
        self.assertEqual(self.usage, [('google', {})])

    def test_source_links(self):
        for url in ['javascript:alert(1)', 'file:///file', 'https://user@example.org', 'https://[', 'http://', None]:
            self.assertFalse(providers.valid_source_url(url))
        self.assertTrue(providers.valid_source_url('https://example.org/?a=b&c=d'))


class TestUsage(unittest.TestCase):
    def test_daily_counts_and_history_round_trip(self):
        with TemporaryDirectory() as folder:
            store = HistoryStore(Path(folder) / 'usage.db')
            with patch('history_store.time.strftime', return_value='2000-01-01'):
                store.record_usage('g', {'total': 9})
            store.record_usage('g', {})
            store.record_usage('other', {'total': 5})
            store.record_usage('g', {'total': 4})
            self.assertEqual(store.usage_summary('g'), dict(today=dict(requests=2, reported=1, tokens=4),
                                                          all=dict(requests=3, reported=2, tokens=13)))
            info = dict(mode='sources', sources=[dict(title='A', url='https://example.org')])
            store.upsert_session('test', [dict(role='user', text='Q'),dict(role='assistant', text='A', answerInfo=info)])
            self.assertEqual(store.get_session('test')['messages'][-1]['answerInfo'], info)

    def test_balance_payload_and_invalid_amount(self):
        row = dict(currency='CNY', total_balance='2.05', topped_up_balance='2.00', granted_balance='0.05')
        with patch.object(providers, '_deepseek_request', return_value=dict(is_available=True,balance_infos=[row])) as req:
            self.assertEqual(providers.deepseek_balance('fake', '')['balances'], [row])
            req.assert_called_once_with('/user/balance', 'fake', '')
            row['total_balance'] = 'NaN'
            with self.assertRaises(ValueError):
                providers.deepseek_balance('fake', '')

    def test_late_balance_after_key_change(self):
        w = Mock(cfg=models(), _balance_cache={}, _balance_pending={})
        QuickAskPopup.request_usage(w, 'custom', False)
        old = w._run_async.call_args.args[1]
        w.cfg['providers']['custom']['api_key'] = 'new'
        QuickAskPopup.request_usage(w, 'custom', False)
        w._run_async.call_args.args[1]({'available': True})
        old({'available': False})
        w._run_js.assert_called_once()
        self.assertTrue(w._run_js.call_args.args[-1]['available'])

    def test_balance_cache_failure_and_key_rotation(self):
        w = Mock(cfg=models(), _balance_cache={}, _balance_pending={})
        w._run_async.side_effect = lambda fn, done: done(fn())
        with patch.object(providers, 'deepseek_balance', side_effect=[{'available': True}, None, None]) as fetch:
            QuickAskPopup.request_usage(w, 'custom', False)
            QuickAskPopup.request_usage(w, 'custom', False)
            QuickAskPopup.request_usage(w, 'deepseek', False)
            self.assertEqual(fetch.call_count, 1)
            QuickAskPopup.request_usage(w, 'custom', True)
            stale = w._run_js.call_args.args[-1]
            self.assertTrue(stale['failed'] and stale['available'])
            w.cfg['providers']['custom']['api_key'] = 'different'
            QuickAskPopup.request_usage(w, 'custom', False)
            self.assertNotIn('available', w._run_js.call_args.args[-1])
            self.assertEqual(fetch.call_count, 3)


class TestInstant(unittest.TestCase):
    def test_default_and_toggle_dispatch(self):
        cfg = app.build_default_config()
        self.assertFalse(cfg['ui']['instant'])
        self.assertEqual(cfg['hotkeys']['toggle_popup'], 'Ctrl+Alt+Q')
        controller = Mock(_capturing_smart=False)
        controller.overlay.isVisible.return_value = False
        app.QuickAskApp._handle_hotkey(controller, app.HOTKEY_ID_TOGGLE)
        controller.popup.toggle_visibility.assert_called_once()
        controller.trigger_smart_ask.assert_not_called()
        controller.trigger_region_capture.assert_not_called()

    def test_pin_work_and_dialog_guards(self):
        w = Mock(_closing=False, _web_ready=True, _dragging=False, _resizing=False, _pinned=False, cfg={'ui':{'instant':True}})
        w._demo_timer.isActive.return_value = w.hide_blocked.return_value = w._is_self_or_owned_active.return_value = False
        self.assertTrue(QuickAskPopup._can_hide(w, automatic=True))
        w._pinned = True
        self.assertFalse(QuickAskPopup._can_hide(w, automatic=True))
        w._pinned = False
        w.hide_blocked.return_value = True
        self.assertFalse(QuickAskPopup._can_hide(w, automatic=True, initial=True))
        w.hide_blocked.return_value = False
        w._is_self_or_owned_active.return_value = True
        self.assertFalse(QuickAskPopup._can_hide(w, automatic=True))

    def test_hide_callback_invalidated_by_focus(self):
        w = Mock(_hide_epoch=1)
        w._can_hide.return_value = True
        QuickAskPopup._request_safe_hide(w, automatic=True)
        check = w.web.page().runJavaScript.call_args.args[-1]
        w._hide_epoch = 2
        check(True)
        w.hide.assert_not_called()
        QuickAskPopup._request_safe_hide(w, automatic=True)
        w.web.page().runJavaScript.call_args.args[-1](True)
        w.hide.assert_called_once()
        w.stop_requested.emit.assert_not_called()
