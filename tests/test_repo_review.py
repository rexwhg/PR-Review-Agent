import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from adapter.repo_review import MODEL, GatewayModel, MockModel, TokenCounter, isolated_gateway_call, run_review
import test_repo_context as fixture

git = fixture.git


def reply(payload, prompt=42, completion=17, finish='stop'):
    return {'choices': [{'message': {'content': json.dumps(payload)}, 'finish_reason': finish}],
            'usage': {'prompt_tokens': prompt, 'completion_tokens': completion}}


def read(path='src/code.txt', revision='head', start=1, end=2):
    return {'tool': 'read', 'revision': revision, 'path': path, 'start_line': start, 'end_line': end}


def revised(message='synthetic issue'):
    return {'findings': [{'file': 'src/code.txt', 'start_line': 1, 'end_line': 2, 'message': message}]}


class RepoReviewTest(unittest.TestCase):
    def setUp(self):
        fixture.RepoContextTest.setUp(self)
        self.findings.update(pr={'repo': 'https://github.com/example/repo', 'pr_number': 1,
                                 'base': self.base, 'head': self.head}, agent='test-agent')
        self.counter = TokenCounter('configs/tokenizer-v41/tokenizer.json')

    def run_case(self, outputs, findings=None, counter=None):
        model = MockModel(outputs)
        result = run_review(self.repo, self.findings if findings is None else findings,
                            ['src'], counter or self.counter, model)
        return result, model

    def test_two_selections_revision_and_provider_usage(self):
        responses = [reply({'operations': [read()], 'done': False}, 11, 3),
                     reply({'operations': [read(revision='base')], 'done': True}, 15, 4),
                     reply(revised(), 20, 7)]
        result, model = self.run_case(responses)
        self.assertEqual(result['trace']['status'], 'ok')
        self.assertEqual(len(model.requests), 3)
        self.assertEqual([x['request'] for x in result['trace']['model_calls']], model.requests)
        self.assertTrue(all(x['model'] == MODEL for x in model.requests))
        self.assertEqual([x['stage'] for x in result['trace']['model_calls']], ['select_1', 'select_2', 'revise'])
        self.assertEqual([x['usage']['prompt_tokens'] for x in result['trace']['model_calls']], [11, 15, 20])
        self.assertEqual(result['trace']['usage_summary'], {'known_prompt_tokens': 46,
                         'known_completion_tokens': 14, 'calls_without_usage': 0})
        self.assertEqual(result['trace']['usage_source'], 'mock')
        self.assertEqual(result['findings']['findings'][0]['producer'], 'test-agent')
        self.assertEqual(len(result['trace']['tools']), 2)
        self.assertIn('needle new', json.dumps(model.requests[1]))
        self.assertIn('"context_tokens":6000', model.requests[0]['messages'][1]['content'])
        self.assertIn('"context_bytes":24000', model.requests[0]['messages'][1]['content'])
        self.assertIn('"operations":5', model.requests[1]['messages'][-1]['content'])
        self.assertIn('needle old', json.dumps(model.requests[2]))
        self.assertEqual(self.counter.count('hello world'), 2)
        self.assertGreater(result['trace']['context_tokens'], 0)

    def test_zero_candidates_get_changed_diff_anchors(self):
        self.assertEqual(self.findings['findings'], [])
        result, model = self.run_case([reply({'operations': [read()], 'done': True}), reply(revised())])
        self.assertEqual(result['trace']['status'], 'ok')
        prompt = model.requests[0]['messages'][1]['content']
        self.assertIn('src/code.txt', prompt)
        self.assertIn('needle new', prompt)
        self.assertEqual(len(result['findings']['findings']), 1)

    def test_two_rounds_are_a_hard_limit_even_when_model_requests_more(self):
        responses = [reply({'operations': [read()], 'done': False}),
                     reply({'operations': [read(revision='base')], 'done': False}), reply(revised())]
        result, model = self.run_case(responses)
        self.assertEqual(result['trace']['status'], 'ok')
        self.assertEqual([x['stage'] for x in result['trace']['model_calls']], ['select_1', 'select_2', 'revise'])
        self.assertEqual(len(model.requests), 3)

    def test_untrusted_inputs_are_filtered_and_golden_paths_denied(self):
        (self.repo / 'src/golden').mkdir()
        (self.repo / 'src/golden/answers').write_text('REFERENCE_SECRET_SENTINEL')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'add excluded data')
        self.findings['pr']['head'] = git(self.repo, 'rev-parse', 'HEAD')
        self.findings['golden'] = 'EXTRA_ROOT_SENTINEL'
        self.findings['pr']['judge_answers'] = 'EXTRA_PR_SENTINEL'
        search = {'tool': 'search', 'revision': 'head', 'directory': 'src', 'query': 'needle'}
        result, model = self.run_case([reply({'operations': [search], 'done': True}), reply(revised())])
        self.assertEqual(result['trace']['status'], 'ok')
        sent = json.dumps(model.requests)
        for secret in ('REFERENCE_SECRET_SENTINEL', 'EXTRA_ROOT_SENTINEL', 'EXTRA_PR_SENTINEL'):
            self.assertNotIn(secret, sent)
        self.assertNotIn('src/golden/answers', sent)
        self.assertIn('untrusted', model.requests[0]['messages'][0]['content'])
        result, _ = self.run_case([reply({'operations': [read('src/golden/answers', start=1, end=1)], 'done': True})])
        self.assertEqual(result['trace']['status'], 'fallback')
        self.assertEqual(result['findings'], self.findings)

    def test_no_match_model_errors_invalid_output_all_preserve_original(self):
        no_match = {'tool': 'search', 'revision': 'head', 'directory': 'src', 'query': 'absent'}
        cases = [[reply({'operations': [no_match], 'done': True})],
                 [{'raise_error': True}],
                 [reply({'operations': [read()], 'done': False}), {'raise_error': True}],
                 [reply({'operations': [read()], 'done': True}), {'raise_error': True}],
                 [reply({'operations': [read()], 'done': True}), reply({'findings': [{'file': '../escape'}]})],
                 [reply({'operations': [read()], 'done': True}), reply({'findings': [
                     {'file': '../escape', 'start_line': 1, 'end_line': 1, 'message': 'bad path'}]})],
                 [reply({'operations': [read()], 'done': True}), reply({'findings': [
                     {'file': 'src/code.txt', 'start_line': 999, 'end_line': 999, 'message': 'bad line'}]})],
                 [reply({'operations': [read()], 'done': True}, finish='length')],
                 [reply({'operations': [read()], 'done': True}, prompt=24001)],
                 [reply({'operations': [{**read(), 'revision': []}], 'done': True})],
                 [{'choices': []}]]
        for responses in cases:
            with self.subTest(responses=responses):
                result, _ = self.run_case(responses)
                self.assertEqual(result['trace']['status'], 'fallback')
                self.assertEqual(result['findings'], self.findings)

    def test_six_operation_limit_and_context_token_limit(self):
        result, model = self.run_case([reply({'operations': [read()] * 7, 'done': True})])
        self.assertEqual(result['trace']['status'], 'fallback')
        self.assertEqual(len(result['trace']['tools']), 7)
        self.assertEqual(len(model.requests), 1)
        class LimitedCounter:
            def count(self, text):
                return 6001 if text.startswith('[{"commit"') else 1
        result, model = self.run_case([reply({'operations': [read()], 'done': True})], counter=LimitedCounter())
        self.assertEqual(result['trace']['reason'], 'context token limit exceeded')
        self.assertEqual(result['findings'], self.findings)
        self.assertEqual(len(model.requests), 1)
        class CumulativeCounter:
            def count(self, text):
                return 3100 if text.startswith('[{"commit"') else 1
        result, model = self.run_case([reply({'operations': [read()], 'done': False}),
                                       reply({'operations': [read(revision='base')], 'done': True}),
                                       reply(revised())],
                                      counter=CumulativeCounter())
        self.assertEqual(result['trace']['status'], 'fallback')
        self.assertEqual(result['trace']['reason'], 'context token limit exceeded')
        self.assertEqual([x['status'] for x in result['trace']['tools']], ['ok', 'rejected'])
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(result['findings'], self.findings)
        class BrokenCounter:
            def count(self, text):
                raise RuntimeError('tokenizer internal error')
        result, model = self.run_case([], counter=BrokenCounter())
        self.assertEqual(result['trace']['status'], 'fallback')
        self.assertEqual(result['trace']['reason'], 'internal_error: RuntimeError')
        self.assertEqual(result['findings'], self.findings)
        self.assertEqual(model.requests, [])

    def test_byte_budget_rejects_and_preserves_original(self):
        responses = [reply({'operations': [read(), read(revision='base')], 'done': False}),
                     reply(revised())]
        with patch('adapter.repo_context.MAX_BYTES', 300):
            result, model = self.run_case(responses)
        self.assertEqual(result['trace']['status'], 'fallback')
        self.assertEqual(result['trace']['reason'], 'context byte limit exceeded')
        self.assertEqual([x['status'] for x in result['trace']['tools']], ['ok', 'rejected'])
        self.assertEqual([x['stage'] for x in result['trace']['model_calls']], ['select_1'])
        self.assertEqual(result['findings'], self.findings)

    def test_invalid_sha_and_git_failure_fall_back_without_model(self):
        self.findings['pr']['head'] = 'bad'
        result, model = self.run_case([])
        self.assertEqual(result['trace']['status'], 'fallback')
        self.assertEqual(model.requests, [])
        self.assertEqual(result['findings'], self.findings)
        self.findings['pr']['head'] = self.head
        with patch('adapter.repo_context.subprocess.Popen', side_effect=OSError('unavailable')):
            result, model = self.run_case([])
        self.assertEqual(result['trace']['status'], 'fallback')
        self.assertEqual(model.requests, [])

    def test_gateway_transport_is_pinned_and_usage_is_retained(self):
        calls = []
        responses = [reply({'operations': [read()], 'done': True}), reply(revised())]
        class Response:
            def __init__(self, payload): self.payload = payload
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, _): return json.dumps(self.payload).encode()
        class Opener:
            def open(self, req, timeout):
                calls.append((req.full_url, req.headers, json.loads(req.data), timeout))
                return Response(responses.pop(0))
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fake-test-key',
                                       'PR_REVIEW_ENDPOINT': 'https://example.invalid/v1/chat/completions'}), \
             patch('urllib.request.build_opener', return_value=Opener()):
            result = run_review(self.repo, self.findings, ['src'], self.counter,
                                GatewayModel(isolated_gateway_call))
        self.assertEqual(result['trace']['status'], 'ok')
        self.assertEqual(result['trace']['usage_source'], 'provider')
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(x[0] == 'https://example.invalid/v1/chat/completions' for x in calls))
        self.assertTrue(all(x[2]['model'] == MODEL for x in calls))
        self.assertTrue(all(x['usage']['prompt_tokens'] == 42 for x in result['trace']['model_calls']))
        self.assertNotIn('fake-test-key', json.dumps(result))

    def test_gateway_cli_requires_explicit_approval_without_writing(self):
        findings = self.repo.parent / (self.repo.name + '-candidate.json')
        self.addCleanup(findings.unlink, missing_ok=True)
        findings.write_text(json.dumps(self.findings))
        output = self.repo.parent / (self.repo.name + '-output')
        result = subprocess.run([sys.executable, '-m', 'adapter.repo_review', '--repo', str(self.repo),
                                 '--findings', str(findings), '--isolated-gateway', '--root', 'src',
                                 '--output', str(output)], capture_output=True, text=True,
                                env={**os.environ, 'PRLAB_REVIEW_APPROVED': '0', 'OPENAI_API_KEY': 'fake'})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('explicit approval', result.stderr)
        self.assertFalse(output.exists())

    def test_cli_missing_tokenizer_preserves_candidate(self):
        findings = self.repo.parent / (self.repo.name + '-candidate.json')
        responses = self.repo.parent / (self.repo.name + '-responses.json')
        output = self.repo.parent / (self.repo.name + '-output')
        self.addCleanup(findings.unlink, missing_ok=True)
        self.addCleanup(responses.unlink, missing_ok=True)
        self.addCleanup(shutil.rmtree, output, ignore_errors=True)
        findings.write_text(json.dumps(self.findings))
        responses.write_text('[]')
        subprocess.run([sys.executable, '-m', 'adapter.repo_review', '--repo', str(self.repo),
                        '--findings', str(findings), '--mock-responses', str(responses), '--root', 'src',
                        '--tokenizer', str(self.repo / 'missing-tokenizer'), '--output', str(output)],
                       check=True, capture_output=True, text=True)
        self.assertEqual(json.loads((output / 'findings.json').read_text()), self.findings)
        self.assertEqual(json.loads((output / 'trace.json').read_text())['status'], 'fallback')


if __name__ == '__main__':
    unittest.main()
