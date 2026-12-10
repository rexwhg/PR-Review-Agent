import unittest

from adapter.repo_context import ContextError
from adapter.repo_review_eof import EofContext
from test_repo_context import RepoContextTest
from test_repo_review import read


class EofTest(unittest.TestCase):
    def setUp(self):
        RepoContextTest.setUp(self)
        self.ctx=EofContext(self.repo,self.base,self.head,['src'])

    def test_read_clips_end_and_preserves_request_and_git_identity(self):
        requested=read(end=60)
        result=self.ctx.execute(requested)[0]
        self.assertEqual((result['start_line'],result['end_line'],result['text']),(1,3,'new\nneedle new\nthird'))
        self.assertEqual(requested['end_line'],60)
        self.assertEqual(result['commit'],self.head)
        self.assertEqual(self.ctx.trace[-1]['requested_operation'],requested)
        self.assertEqual(len(self.ctx.trace),1)

    def test_finding_validation_is_still_strict(self):
        with self.assertRaises(ContextError):self.ctx._read(self.head,'src/code.txt',1,60)

    def test_start_beyond_eof_and_oversize_request_still_fail(self):
        for operation in [read(start=4,end=5),read(start=1,end=201)]:
            with self.assertRaises(ContextError):self.ctx.execute(operation)

    def test_denied_files_and_scope_remain_denied(self):
        for path in ['src/link','src/binary','src/invalid-utf8','other.txt','../outside']:
            with self.assertRaises(ContextError):self.ctx.execute(read(path=path,end=60))
