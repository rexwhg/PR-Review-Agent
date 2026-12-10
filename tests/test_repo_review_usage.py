import json
import unittest
from adapter.repo_review import MockModel
from adapter.repo_review_usage import run_review
from test_repo_review_imports import ImportsTest
from test_repo_context import git
from test_repo_review import reply


class UsageTest(unittest.TestCase):
    def setUp(self):
        ImportsTest.setUp(self)
        (self.repo/'src/consumer.ts').write_text("import {call} from '~defs';\ncall('activate');\n")
        (self.repo/'src/client.ts').write_text('export const dispatch = () => thing.activate();\n')
        git(self.repo,'add','.');git(self.repo,'commit','-qm','action usage');self.head=git(self.repo,'rev-parse','HEAD')
        self.findings['pr']['head']=self.head

    def test_action_pattern_is_derived_from_diff_and_actual_caller_is_read(self):
        model=MockModel([reply(dict(findings=[])),reply(dict(findings=[]))])
        r=run_review(self.repo,self.findings,['src'],self.counter,model)
        self.assertEqual(r['trace']['status'],'ok');self.assertEqual(len(model.requests),2)
        payload=json.loads(model.requests[0]['messages'][1]['content'].split('\n',1)[1])
        self.assertIn('src/client.ts',{r['path'] for r in payload['repository_evidence']})
        search=next(t for t in r['trace']['tools'] if t['operation']['tool']=='search')
        self.assertEqual(search['operation']['query'],'.activate(')
        self.assertLessEqual(len(r['trace']['tools']),6)
