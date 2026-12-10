import json
import unittest

from adapter.repo_review import MockModel
from adapter.repo_review_discovery import run_review
from test_repo_review_imports import ImportsTest
from test_repo_review import reply


class DiscoveryTest(unittest.TestCase):
    def setUp(self):ImportsTest.setUp(self)

    def test_independent_stage_never_receives_prior_candidate_text(self):
        model=MockModel([reply(dict(findings=[])),reply(dict(findings=[]))])
        r=run_review(self.repo,self.findings,['src'],self.counter,model)
        self.assertEqual(r['trace']['status'],'ok')
        first=json.loads(model.requests[0]['messages'][1]['content'].split('\n',1)[1])
        self.assertNotIn('candidate_findings',first)
        self.assertNotIn('Synthetic claim',json.dumps(first))
        second=json.loads(model.requests[1]['messages'][1]['content'].split('\n',1)[1])
        self.assertEqual(second['candidate_findings'][0]['message'],'Synthetic claim')
        self.assertEqual([c['stage'] for c in r['trace']['model_calls']],['discover','revise'])

    def test_bad_discovery_stops_before_reconciliation(self):
        model=MockModel([reply(dict(findings=[]),finish='length')])
        r=run_review(self.repo,self.findings,['src'],self.counter,model)
        self.assertEqual(r['trace']['status'],'fallback');self.assertEqual(len(model.requests),1)
