import json
import unittest

from adapter.repo_review import MockModel, TokenCounter
from adapter.repo_review_definitions import run_review, DEFINITIONS
from test_repo_context import RepoContextTest
from test_repo_review import reply, read, revised


class DefinitionsTest(unittest.TestCase):
    def setUp(self):
        RepoContextTest.setUp(self)
        self.findings.update(pr=dict(repo='https://github.com/example/repo',pr_number=1,
                                    base=self.base,head=self.head),agent='synthetic')

    def test_definition_requirement_and_evidence_reach_revision(self):
        model=MockModel([reply(dict(operations=[read()],done=True)),reply(revised())])
        result=run_review(self.repo,self.findings,['src'],TokenCounter('configs/tokenizer-v41/tokenizer.json'),model)
        self.assertEqual(result['trace']['status'],'ok')
        self.assertIn(DEFINITIONS,model.requests[-1]['messages'][0]['content'])
        self.assertIn('needle new',json.dumps(model.requests[-1]))
        self.assertEqual(len(model.requests),2)

    def test_added_prompt_cannot_bypass_input_limit(self):
        class Counter:
            def count(self,text): return 24001 if DEFINITIONS in text else 1
        model=MockModel([])
        result=run_review(self.repo,self.findings,['src'],Counter(),model)
        self.assertEqual(result['trace']['status'],'fallback')
        self.assertEqual(model.requests,[])
        self.assertEqual(result['trace']['model_calls'][0]['status'],'prompt_limit')
