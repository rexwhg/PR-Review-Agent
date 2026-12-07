import unittest
from adapter.repo_review_full_diff import anchors


class DiffTest(unittest.TestCase):
    def test_functional_hunk_after_imports_is_retained_and_truncation_reported(self):
        class Context:
            commits={'base':'b','head':'h'}
            def changed_anchors(self):return ['src/a.ts','src/b.ts']
            def _git(self,*args,**kwargs):
                return (('imports\n'*180+'+statefulHelper.init();\n') if args[-1]=='src/a.ts' else 'x'*7000).encode()
        result=anchors(Context())
        self.assertIn('statefulHelper.init()',result[0]['diff_excerpt'])
        self.assertFalse(result[0]['truncated']);self.assertTrue(result[1]['truncated'])
        self.assertLessEqual(sum(len(r['diff_excerpt']) for r in result),12000)
