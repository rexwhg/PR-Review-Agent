import json
import unittest
from unittest.mock import patch

from adapter import repo_review, repo_review_bindings
from scripts.benchmark_python_bindings import API, CLIENT, HANDLER, SOURCE, TEST, DEFAULT
import test_replay_stopped_selection as stopped
import test_repo_review as fixture
from test_repo_review import git, read, reply, revised


class PythonBindingsTest(unittest.TestCase):
    setUp = fixture.RepoReviewTest.setUp

    def commit(self, delta):
        for name, text in {**DEFAULT, **delta}.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'synthetic')
        self.findings['pr']['head'] = git(self.repo, 'rev-parse', 'HEAD')
        self.findings.update(revised('original'))

    def review(self, runner=repo_review_bindings.run_review, query='submit', directory='src', end=3):
        op = dict(tool='search', query=query, directory=directory, revision='head')
        model = repo_review.MockModel([reply(dict(operations=[read(TEST, end=end)], done=False)),
                                       reply(dict(operations=[op], done=True)), reply(revised())])
        result = runner(self.repo, self.findings, ['src'], self.counter, model)
        trace = result['trace']
        if trace['status'] == 'fallback':
            self.assertEqual(result['findings'], self.findings)
            self.assertNotIn('revise', [x['stage'] for x in trace['model_calls']])
        else:
            self.assertEqual(len(model.requests), 3)
            self.assertIn(repo_review.compact(trace['tools'][1]['results']),
                          model.requests[-1]['messages'][-2]['content'])
        return trace

    def test_bound_chain_and_outside_call_reach_revision(self):
        self.commit({API: 'from .handler import deliver as submit\n',
                     HANDLER: 'async def deliver(x): pass\n', CLIENT: 'from library import api\napi.submit(3)\n',
                     'src/library/other.py': 'def submit(a,b): pass\n'})
        (self.repo / HANDLER).write_text('WORKTREE_ONLY')
        before = self.review(repo_review.run_review)
        after = self.review()
        self.assertEqual([x['request'] for x in before['model_calls'][:2]],
                         [x['request'] for x in after['model_calls'][:2]])
        self.assertIn('src/library/other.py', str(before['tools']))
        rows = after['tools'][1]['results']
        self.assertEqual([(r['path'], r['start_line']) for r in rows],
                         [(API, 1), (HANDLER, 1), (CLIENT, 1), (CLIENT, 2)])
        for r in rows:
            self.assertEqual(r['blob'], git(self.repo, 'rev-parse', r['commit'] + ':' + r['path']))
        self.assertNotIn('WORKTREE_ONLY', str(after))

    def test_multiple_patch_targets_and_direct_use_of_reexport(self):
        source = SOURCE + "mock.patch('library.api.other')\napi.other()\n"
        self.commit({TEST: source, API: "from .handler import submit\nsubmit(3)\n"})
        rows = self.review(end=5)['tools'][1]['results']
        self.assertEqual([(r['path'], r['start_line']) for r in rows],
                         [(API, 1), (HANDLER, 1), (API, 2)])

    def test_ambiguous_patch_suffix_is_not_resolved(self):
        source = SOURCE + "import other.api as second\nmock.patch('other.api.submit')\nsecond.submit()\n"
        self.commit({TEST: source})
        self.assertEqual(self.review(end=6)['tools'][1]['results'], [])

    def test_rebinding_and_unresolved_paths_abstain(self):
        for delta in ({TEST: SOURCE.replace('api.submit(1', 'api = other; api.submit(1')},
                      {TEST: SOURCE.replace('api.submit(1', 'def test_it(api): api.submit(1')},
                      {API: 'from .handler import submit\nsubmit = other\n'},
                      {API: 'submit = factory()\n'},
                      {HANDLER: 'from library.api import submit\n'},
                      {HANDLER: 'def submit(:\n'},
                      {'src/library/api/__init__.py': 'def submit(): pass\n'}):
            with self.subTest(delta=delta):
                self.commit(delta)
                trace = self.review()
                self.assertEqual(trace['status'], 'ok')
                self.assertEqual(trace['tools'][1]['results'], [])

    def test_getattr_requires_builtin_constant_name_and_actual_call(self):
        for call, expected in (("getattr(api, 'submit')(3)", True),
                               ("getattr = fake; getattr(api, 'submit')(3)", False),
                               ("def run(getattr): return getattr(api, 'submit')(3)", False),
                               ("getattr(api, name)(3)", False), ("handler = getattr(api, 'submit')", False)):
            with self.subTest(call=call):
                self.commit({CLIENT: 'from library import api\n' + call + '\n'})
                rows = self.review()['tools'][1]['results']
                self.assertEqual([r['text'] for r in rows if r['path'] == CLIENT],
                                 ['from library import api', call] if expected else [])

    def test_getattr_folds_unique_module_string_constant(self):
        deep = 'name = ' + ' + '.join(["''"] * 3000) + " + 'submit'"
        for body, expected in (("name = 'sub' + 'mit'\ngetattr(api, name)(3)", [1, 3]),
                               ("getattr(api, 'sub' + 'mit')(3)", [1, 2]),
                               (deep + "\ngetattr(api, name)(3)", [1, 3]),
                               ("name = 'submit'\nname = 'other'\ngetattr(api, name)(3)", []),
                               ("name = 'sub'\nname += 'mit'\ngetattr(api, name)(3)", []),
                               ("def run(): return getattr(api, name)(3)\nname = 'submit'", []),
                               ("if flag:\n    name = 'submit'\ngetattr(api, name)(3)", []),
                               ("name = prefix + 'mit'\ngetattr(api, name)(3)", []),
                               ("name = 'submit'\ndef run(name): return getattr(api, name)(3)", []),
                               ("name = 'submit' + '_all'\ngetattr(api, name)(3)", []),
                               ("name = 'submit'\nhandler = getattr(api, name)", [])):
            with self.subTest(body=body[-60:]):
                self.commit({CLIENT: 'from library import api\n' + body + '\n'})
                rows = self.review()['tools'][1]['results']
                self.assertEqual([r['path'] for r in rows][:2], [API, HANDLER])
                self.assertEqual([r['start_line'] for r in rows if r['path'] == CLIENT], expected)

    def test_denied_roots_and_nonregular_files(self):
        (self.repo / 'src/link.py').symlink_to('library/api.py')
        self.commit({'src/golden/answer.py': 'from library import api\napi.submit("DENIED")\n',
                     'outside.py': 'from library import api\napi.submit("DENIED")\n'})
        trace = self.review()
        self.assertEqual(trace['status'], 'ok')
        self.assertNotIn('DENIED', json.dumps(trace))
        self.assertEqual([r['path'] for r in trace['tools'][1]['results']], [API, HANDLER])
        self.assertEqual(self.review(directory='../src')['status'], 'fallback')

    def test_preserves_unrelated_literal_search(self):
        self.commit({CLIENT: 'needle = 1\n'})
        for kwargs in (dict(query='needle'), dict(end=2), dict(query='def submit(')):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.review(**kwargs)['tools'], self.review(repo_review.run_review, **kwargs)['tools'])

    def test_limits_reject_whole_search_and_keep_candidates(self):
        self.commit({})
        for setting, limit, reason in (('repo_context.MAX_FILES', 2, 'file limit'),
                                       ('repo_context.MAX_SEARCH_LINES', 1, 'line limit'),
                                       ('repo_context.MAX_BYTES', 500, 'byte limit')):
            with self.subTest(setting=setting):
                with patch('adapter.' + setting, limit):
                    result = self.review()
                self.assert_rejected(result, reason)

    def test_token_limit_rejects_whole_search(self):
        self.commit({})
        with patch.object(self.counter, 'count', side_effect=lambda s: 6001 if s.startswith('[{') and HANDLER in s else 1):
            self.assert_rejected(self.review(), 'token limit')

    def assert_rejected(self, result, reason):
        self.assertEqual(result['status'], 'fallback')
        self.assertIn(reason, result['reason'])
        self.assertEqual(len(result['tools']), 2)
        self.assertNotIn('results', result['tools'][-1])


class StoppedSelectionTest(unittest.TestCase):
    setUp = stopped.StopReplayTest.setUp
    commit_and_record = stopped.StopReplayTest.commit_and_record

    def test_replay_empty_stop_without_running_overflowing_literal_arms(self):
        (self.repo / CLIENT).write_text('from library import api\napi.submit(3)\n')
        (self.repo / 'src/library/noise.py').write_text('# submit\n' * 121)
        self.commit_and_record()
        args = self.repo, self.findings, ['src'], self.counter, self.archive
        with self.assertRaisesRegex(ValueError, 'search result line limit'):
            stopped.compare(*args)
        result = stopped.compare(*args, bindings_only=True)
        self.assertEqual(set(result['arms']), {'stop', 'bindings'})
        rows = result['arms']['bindings']['tools'][-1]['results']
        self.assertEqual([r['path'] for r in rows], [API, HANDLER, CLIENT, CLIENT])
