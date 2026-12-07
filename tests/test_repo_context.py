import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from adapter.repo_context import ContextError, RepoContext, replay


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL, text=True).strip()


class RepoContextTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        git(self.repo, 'init', '-q')
        git(self.repo, 'config', 'user.email', 'test@example.invalid')
        git(self.repo, 'config', 'user.name', 'Test')
        (self.repo / 'src').mkdir()
        (self.repo / 'src/code.txt').write_text('old\nneedle old\n', encoding='utf-8')
        (self.repo / 'src/binary').write_bytes(b'hello\0needle')
        (self.repo / 'src/control').write_bytes(b'hello\x01needle')
        (self.repo / 'src/invalid-utf8').write_bytes(b'\xffneedle')
        (self.repo / 'src/link').symlink_to('code.txt')
        (self.repo / 'src/long.txt').write_text('x' * 24100, encoding='utf-8')
        (self.repo / 'other.txt').write_text('outside')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'base')
        self.base = git(self.repo, 'rev-parse', 'HEAD')
        (self.repo / 'src/code.txt').write_text('new\nneedle new\nthird\n', encoding='utf-8')
        git(self.repo, 'add', '.')
        git(self.repo, 'update-index', '--add', '--cacheinfo', f'160000,{self.base},src/module')
        git(self.repo, 'commit', '-qm', 'head')
        self.head = git(self.repo, 'rev-parse', 'HEAD')
        self.findings = {'pr': {'base': self.base, 'head': self.head}, 'agent': 'mock', 'findings': []}

    def service(self):
        return RepoContext(self.repo, self.base, self.head, ['src'])

    def read(self, path='src/code.txt', revision='head', start=1, end=2):
        return {'tool': 'read', 'revision': revision, 'path': path, 'start_line': start, 'end_line': end}

    def test_fixed_git_objects_and_trace(self):
        (self.repo / 'src/code.txt').write_text('uncommitted change')
        context = self.service()
        old = context.execute(self.read(revision='base'))[0]
        new = context.execute(self.read())[0]
        self.assertEqual(old['text'], 'old\nneedle old')
        self.assertEqual(new['text'], 'new\nneedle new')
        self.assertNotEqual(old['blob'], new['blob'])
        self.assertEqual(new['commit'], self.head)
        self.assertEqual(new['blob'], git(self.repo, 'rev-parse', self.head + ':src/code.txt'))
        self.assertEqual(context.trace[1]['status'], 'ok')

    def test_read_line_limit_includes_both_endpoints(self):
        (self.repo / 'src/code.txt').write_text('line\n' * 201)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'read limit')
        context = RepoContext(self.repo, self.base, git(self.repo, 'rev-parse', 'HEAD'), ['src'])
        self.assertEqual(len(context.execute(self.read(start=1, end=200))[0]['text'].splitlines()), 200)
        with self.assertRaisesRegex(ContextError, 'invalid line range'):
            context.execute(self.read(start=1, end=201))

    def test_repository_fsmonitor_configuration_does_not_execute(self):
        marker = self.repo / 'fsmonitor-executed'
        hook = self.repo / 'fsmonitor-hook'
        hook.write_text('#!/bin/sh\ntouch "' + str(marker) + '"\n')
        hook.chmod(0o755)
        git(self.repo, 'config', 'core.fsmonitor', str(hook))
        context = self.service()
        context.changed_anchors()
        context.execute(self.read())
        self.assertFalse(marker.exists())

    def test_literal_search_scope_and_skips_non_text(self):
        result = self.service().execute({'tool': 'search', 'revision': 'head', 'directory': 'src', 'query': 'needle'})
        self.assertEqual([(x['path'], x['start_line'], x['text']) for x in result], [('src/code.txt', 2, 'needle new')])
        self.assertEqual(self.service().execute({'tool': 'search', 'revision': 'head', 'directory': 'src', 'query': 'needle.*'}), [])

    def test_reject_escape_links_submodules_and_bad_inputs(self):
        for path in ['../other.txt', '/etc/passwd', 'src/../../other.txt', 'other.txt', 'src/link', 'src/module', 'src/binary', 'src/control', 'src/invalid-utf8', 'src/link/child', ':src/code.txt']:
            with self.subTest(path=path), self.assertRaises(ContextError):
                self.service().execute(self.read(path=path))
        for start, end in [(0, 1), (1, 121), (2, 1), (1, 99), (True, 2)]:
            with self.subTest(start=start, end=end), self.assertRaises(ContextError):
                self.service().execute(self.read(start=start, end=end))
        with self.assertRaises(ContextError):
            RepoContext(self.repo, 'HEAD', self.head, ['src'])
        with self.assertRaises(ContextError):
            self.service().execute({**self.read(), 'revision': 'other'})

    def test_limits_duplicates_and_unchanged_fallback(self):
        context = self.service()
        for _ in range(6):
            context.execute(self.read())
        with self.assertRaisesRegex(ContextError, 'operation limit'):
            context.execute(self.read())
        self.assertEqual(len(context.trace), 7)
        result = replay(self.repo, self.findings, [self.read(), self.read('src/link')], ['src'])
        self.assertEqual(result['status'], 'fallback')
        self.assertEqual(result['findings'], self.findings)
        self.assertEqual(result['context'], [])
        self.assertEqual([x['status'] for x in result['trace']], ['ok', 'rejected'])
        with self.assertRaisesRegex(ContextError, 'byte limit'):
            self.service().execute(self.read('src/long.txt', start=1, end=1))

    def test_zero_findings_can_retrieve_and_no_match_returns_empty(self):
        search = {'tool': 'search', 'revision': 'head', 'directory': 'src', 'query': 'needle'}
        result = replay(self.repo, self.findings, [search], ['src'])
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['findings']['findings'], [])
        self.assertTrue(result['context'])
        self.assertEqual(result['anchors'], ['src/code.txt'])
        failed = replay(self.repo, self.findings, [{**search, 'query': 'absent'}], ['src'])
        self.assertEqual(failed['status'], 'ok')
        self.assertEqual(failed['context'], [])
        self.assertEqual(failed['findings'], self.findings)
        with patch('adapter.repo_context.subprocess.Popen', side_effect=OSError('git unavailable')):
            failed = replay(self.repo, self.findings, [search], ['src'])
        self.assertEqual(failed['status'], 'fallback')
        self.assertEqual(failed['findings'], self.findings)
        self.assertEqual(failed['context'], [])

    def test_refuses_binary_and_search_file_limits(self):
        (self.repo / 'src/huge').write_bytes(b'a' * (256 * 1024 + 1))
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'huge')
        head = git(self.repo, 'rev-parse', 'HEAD')
        context = RepoContext(self.repo, self.base, head, ['src'])
        with self.assertRaisesRegex(ContextError, 'blob too large'):
            context.execute(self.read('src/huge', start=1, end=1))
        (self.repo / 'src/huge').unlink()
        for i in range(201):
            (self.repo / 'src' / f'file-{i}').write_text('needle')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-qm', 'many files')
        context = RepoContext(self.repo, self.base, git(self.repo, 'rev-parse', 'HEAD'), ['src'])
        with self.assertRaisesRegex(ContextError, 'search file limit'):
            context.execute({'tool': 'search', 'revision': 'head', 'directory': 'src', 'query': 'needle'})

    def test_search_limits_matching_lines_and_serialized_context(self):
        (self.repo / 'src/code.txt').write_text('needle\n' * 121)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'many matches')
        context = RepoContext(self.repo, self.base, git(self.repo, 'rev-parse', 'HEAD'), ['src'])
        with self.assertRaisesRegex(ContextError, 'search result line limit'):
            context.execute({'tool': 'search', 'revision': 'head', 'directory': 'src', 'query': 'needle'})
        (self.repo / 'src/code.txt').write_text('"' * 13000)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'escaped text')
        context = RepoContext(self.repo, self.base, git(self.repo, 'rev-parse', 'HEAD'), ['src'])
        with self.assertRaisesRegex(ContextError, 'byte limit'):
            context.execute(self.read(end=1))


if __name__ == '__main__':
    unittest.main()
