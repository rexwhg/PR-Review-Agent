import copy
import json
import unittest
from unittest.mock import patch

from scripts.replay_stopped_selection import compare, patched_call, replay
import test_repo_review as fixture
from test_repo_review import git, read, reply

TEST_SOURCE = """import library.api as api
mock.patch('library.api.submit')
api.submit(1, 2)
"""


class StopReplayTest(unittest.TestCase):
    def setUp(self):
        fixture.RepoReviewTest.setUp(self)
        (self.repo / 'src/library').mkdir()
        (self.repo / 'src/library/api.py').write_text('from library.handler import submit\n')
        (self.repo / 'src/library/handler.py').write_text('def submit(x): pass\n')
        (self.repo / 'src/test_api.py').write_text(TEST_SOURCE)
        self.commit_and_record()

    def commit_and_record(self):
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'fixture')
        self.findings['pr']['head'] = git(self.repo, 'rev-parse', 'HEAD')
        result, _ = fixture.RepoReviewTest.run_case(self, [
            reply(dict(operations=[read('src/test_api.py', end=3)], done=False)),
            reply(dict(operations=[], done=True)), reply(dict(findings=[]))])
        self.archive = result['trace']
        self.archive['usage_source'] = 'provider'  # Synthetic archive shape.

    def compare(self):
        return compare(self.repo, self.findings, ['src'], self.counter, self.archive)

    def test_revision_inputs_use_fixed_git_objects_without_overwriting_original(self):
        original = copy.deepcopy(self.archive)
        (self.repo / 'src/library/handler.py').write_text('WORKTREE_ONLY')
        result = self.compare()
        self.assertEqual(original, self.archive)
        self.assertTrue(result['package_preserves_external_hits'])
        arms = result['arms']
        self.assertEqual(arms['stop']['tools'], self.archive['tools'])
        hits = arms['package']['tools'][-1]['results']
        self.assertEqual([r['text'] for r in hits], ['from library.handler import submit', 'def submit(x): pass'])
        self.assertEqual(arms['definition']['tools'][-1]['results'], hits[1:])
        self.assertEqual(result['historical_revise_prompt_tokens'], 42)
        self.assertEqual(arms['stop']['estimated_serialized_tokens'],
                         original['model_calls'][-1]['estimated_serialized_tokens'])
        self.assertLess(arms['package']['estimated_serialized_tokens'],
                        arms['references']['estimated_serialized_tokens'])

    def test_narrowing_can_drop_an_external_caller(self):
        (self.repo / 'src/caller.py').write_text('api.submit(3)\n')
        self.commit_and_record()
        self.assertFalse(self.compare()['package_preserves_external_hits'])

    def test_stale_or_nonempty_stop_rejected(self):
        revise = self.archive['model_calls'][2]
        with patch.dict(revise, estimated_serialized_tokens=revise['estimated_serialized_tokens'] + 1):
            with self.assertRaisesRegex(ValueError, 'tokenizer measurement mismatch'):
                self.compare()
        with patch.dict(revise['request'], model='different'):
            with self.assertRaisesRegex(ValueError, '^archived request mismatch$'):
                self.compare()
        self.archive['model_calls'][1]['response'] = reply(dict(operations=[read()], done=True))
        with self.assertRaisesRegex(ValueError, 'empty stop'):
            self.compare()

    def test_search_does_not_bypass_tool_limits(self):
        # Leave all four changed anchors visible, but reject the larger src tree.
        with patch('adapter.repo_context.MAX_FILES', 5):
            with self.assertRaisesRegex(ValueError, 'search file limit'):
                self.compare()

    def test_no_guess_when_missing_or_ambiguous(self):
        for text in ('api.submit(1)', TEST_SOURCE + "mock.patch('library.api.other')\napi.other()"):
            with self.assertRaises(ValueError):
                patched_call(text)

    def test_reject_changed_input_before_reading_checkout(self):
        (self.repo / 'original-live-sha256.json').write_text(json.dumps({'c/input/findings.json': 'stale'}))
        (self.repo / 'c/input').mkdir(parents=True)
        (self.repo / 'c/input/findings.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            replay(self.repo)
