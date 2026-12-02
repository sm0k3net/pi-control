import importlib.util
import json
import stat
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
import usb_backup

spec = importlib.util.spec_from_file_location('diagnostics_platform', SRC / 'dashboard_platform.py')
platform = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'cloud_postgres': SimpleNamespace(), 'node_features': SimpleNamespace(),
                              'remote_desktop': SimpleNamespace(MAC_GET=set()), 'platform_events': SimpleNamespace()}):
    spec.loader.exec_module(platform)

REPORT = {'snapshot': {'cores': 4, 'load_1m': 0.5, 'temperature_c': 40, 'memory_available_mib': 4096},
          'findings': []}
CONFIG = {'preferred': 'deepseek', 'providers': {name: {'model': name + '-model'}
           for name in platform.DIAGNOSTICS_PROVIDERS}, 'local_model': 'qwen3:0.6b'}
KEYS = dict.fromkeys(platform.DIAGNOSTICS_PROVIDERS, 'test-key')


class DiagnosticsTest(unittest.TestCase):
    def test_external_first_then_local_with_precise_attempts(self):
        failed = urllib.error.HTTPError('https://example.invalid', 429, 'limit', {}, None)
        with patch.object(platform, 'diagnostics_http', side_effect=[failed, OSError(), TimeoutError(), TimeoutError()]) as http, \
             patch.object(platform, 'diagnostics_ollama', return_value=('Test answer', 'ok')) as local:
            result = platform.diagnostics_explain(REPORT, CONFIG, KEYS, True, 'English')
        self.assertEqual(result['source'], 'ollama')
        self.assertEqual([call.args[0] for call in http.call_args_list],
                         [platform.DIAGNOSTICS_PROVIDERS[key] for key in ('deepseek', 'openrouter', 'opencode-go', 'opencode')])
        self.assertEqual(result['attempts'][0], {'provider': 'deepseek', 'reason': 'quota'})
        self.assertEqual(json.loads(local.call_args.args[1][1]['content']), REPORT)
        self.assertNotIn('tools', http.call_args.args[1])

    def test_success_stops_fallback_chain(self):
        with patch.object(platform, 'diagnostics_http', return_value={
            'choices': [{'message': {'content': 'Diagnosis'}}]}) as http, \
             patch.object(platform, 'diagnostics_ollama') as local:
            report = platform.diagnostics_explain(REPORT, CONFIG, KEYS, True, 'Russian')
        self.assertEqual(report['source'], 'deepseek')
        self.assertEqual(report['answer'], 'Diagnosis')
        http.assert_called_once()
        local.assert_not_called()

    def test_openrouter_reasoning_exhaustion_is_reported_and_falls_back(self):
        config = {**CONFIG, 'preferred': 'openrouter'}
        empty = {'choices': [{'finish_reason': 'length', 'message': {'content': None,
                                                                    'reasoning': 'internal'}}]}
        answer = {'choices': [{'message': {'content': [{'type': 'text', 'text': 'Diagnosis'}]}}]}
        with patch.object(platform, 'diagnostics_http', side_effect=[empty, answer]) as http:
            result = platform.diagnostics_explain(REPORT, config, KEYS, True, 'English')
        self.assertEqual(result['answer'], 'Diagnosis')
        self.assertEqual(result['attempts'], [{'provider': 'openrouter', 'reason': 'output_limit'}])
        request = http.call_args_list[0]
        self.assertGreater(request.args[1]['max_tokens'], 700)
        self.assertEqual(request.args[1]['reasoning'], {'effort': 'low', 'exclude': True})
        self.assertEqual(request.kwargs['timeout'], 40)

    def test_openrouter_http_200_with_embedded_quota_error(self):
        config = {**CONFIG, 'preferred': 'openrouter', 'local_model': ''}
        with patch.object(platform, 'diagnostics_http', return_value={'error': {'code': 429}}):
            result = platform.diagnostics_explain(REPORT, config, {'openrouter': 'key'}, True, 'English')
        self.assertEqual(result['attempts'], [{'provider': 'openrouter', 'reason': 'quota'}])
        self.assertEqual(result['source'], 'rules')

    def test_no_cloud_without_opt_in(self):
        with patch.object(platform, 'diagnostics_http') as http, \
             patch.object(platform, 'diagnostics_ollama', return_value=(None, 'resource_guard')):
            result = platform.diagnostics_explain(REPORT, CONFIG, KEYS, False, 'English')
        http.assert_not_called()
        self.assertEqual(result['source'], 'rules')
        self.assertEqual(result['attempts'], [{'provider': 'ollama', 'reason': 'resource_guard'}])

    def test_local_model_is_installed_and_only_runs_with_headroom(self):
        with patch.dict(sys.modules, {'extras': SimpleNamespace(get_ip=lambda: '172.17.0.5')}), \
             patch.object(platform, 'diagnostics_http', side_effect=[
                 {'models': [{'name': 'qwen3:0.6b'}]}, {'message': {'content': 'Local diagnosis'}}]) as http:
            model = 'qwen3:0.6b'
            self.assertEqual(platform.diagnostics_ollama(model, [], {**REPORT['snapshot'], 'temperature_c': 75}),
                             (None, 'resource_guard'))
            http.assert_not_called()
            self.assertEqual(platform.diagnostics_ollama(model, [], REPORT['snapshot']),
                             ('Local diagnosis', 'ok'))
            self.assertEqual(http.call_args.args[1]['keep_alive'], 0)
            self.assertEqual(http.call_args.args[1]['options']['num_thread'], 2)

    def test_only_redacted_provider_status_is_exposed(self):
        with tempfile.TemporaryDirectory() as path:
            root = Path(path)
            with patch.object(platform, 'ROOT', root), patch.object(platform, 'DIAGNOSTICS_CONFIG', root/'diagnostics'):
                usb_backup.save(root/'ai-providers.json', {'openrouter': 'legacy-test-value'})
                self.assertTrue(platform.diagnostics_status()['providers']['openrouter']['has_key'])
                result = platform.diagnostics_save({'preferred': 'openrouter', 'providers': {
                    'opencode': {'key': 'unit-test-key', 'model': 'deepseek-v4-flash'},
                    'openrouter': {'clear': True}}})
                self.assertFalse(result['providers']['openrouter']['has_key'])
                self.assertTrue(result['providers']['opencode']['has_key'])
                self.assertNotIn('unit-test-key', json.dumps(result))
                self.assertEqual(stat.S_IMODE((root/'diagnostics').stat().st_mode), 0o600)

    def test_job_state_is_session_bound(self):
        with patch.object(platform, 'DIAGNOSTICS_JOB', {}), \
             patch.object(platform, 'diagnostics_snapshot', return_value=REPORT), \
             patch.object(platform, 'diagnostics_config', return_value=({}, {})):
            job = platform.diagnostics_action(b'owner', {'op': 'start'})
            with self.assertRaises(ValueError):
                platform.diagnostics_action(b'other', {'op': 'poll', 'job': job['id']})
            for _ in range(100):
                state = platform.diagnostics_action(b'owner', {'op': 'poll', 'job': job['id']})
                if state['state'] != 'running':
                    break
                time.sleep(.01)
            self.assertEqual(state['source'], 'rules')
            self.assertNotIn('owner', state)

    def test_only_text_completions_are_accepted(self):
        with self.assertRaises(ValueError):
            platform.diagnostics_text({'message': {'content': 'Text', 'tool_calls': [{'type': 'function'}]}}, local=True)
        self.assertIsNone(platform.RefuseRedirects().redirect_request(None, None, 302, '', {}, 'https://example.invalid'))
