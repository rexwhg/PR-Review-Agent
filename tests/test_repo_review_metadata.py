import unittest
from adapter.repo_review_metadata import validate


class MetadataTest(unittest.TestCase):
    def setUp(self):
        class Context:
            commits={'head':'h'}
            def _read(self,*args):
                if args[-1]>2:raise ValueError('range')
        self.ctx=Context();self.issue=dict(file='src/a.ts',start_line=1,end_line=2,message='original')

    def test_known_metadata_recorded_without_changing_core_finding(self):
        meta=[];value=dict(self.issue,severity='high');out=validate(self.ctx,'agent',[value],meta)
        self.assertEqual(out,[dict(self.issue,producer='agent')]);self.assertEqual(meta,[dict(index=0,severity='high')])
        self.assertEqual(value['severity'],'high')

    def test_unknown_fields_and_invalid_metadata_still_fail(self):
        for issue in [dict(self.issue,unexpected=True),dict(self.issue,severity='invented')]:
            with self.assertRaises(ValueError):validate(self.ctx,'agent',[issue],[])

    def test_git_range_validation_remains_strict(self):
        with self.assertRaises(ValueError):validate(self.ctx,'agent',[dict(self.issue,end_line=3,severity='low')],[])
