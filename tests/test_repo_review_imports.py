import json
import unittest

from adapter.repo_review import MockModel, TokenCounter
from adapter.repo_review_imports import run_review, module_path
from adapter.repo_context import RepoContext, ContextError
from test_repo_context import RepoContextTest, git
from test_repo_review import reply


class ImportsTest(unittest.TestCase):
    def setUp(self):
        RepoContextTest.setUp(self)
        (self.repo/'src/types').mkdir()
        (self.repo/'src/types/state.ts').write_text('export type State = {visible: boolean};\n')
        (self.repo/'src/defs.ts').write_text("import type {State} from './types/state';\nexport const call = (s:State) => s.visible;\n")
        (self.repo/'src/consumer.ts').write_text('export const result = false;\n')
        git(self.repo,'add','.');git(self.repo,'commit','-qm','modules');self.base=git(self.repo,'rev-parse','HEAD')
        (self.repo/'src/consumer.ts').write_text("import {call} from '~defs';\nexport const result = call({visible:false});\n")
        git(self.repo,'add','.');git(self.repo,'commit','-qm','import');self.head=git(self.repo,'rev-parse','HEAD')
        self.findings=dict(pr=dict(repo='https://github.com/example/repo',pr_number=1,base=self.base,head=self.head),agent='synthetic',
            findings=[dict(file='src/consumer.ts',start_line=2,end_line=2,message='Synthetic claim')])
        self.counter=TokenCounter('configs/tokenizer-v41/tokenizer.json')

    def test_one_real_model_stage_contains_located_import_type_and_window(self):
        model=MockModel([reply(dict(findings=[]))]);r=run_review(self.repo,self.findings,['src'],self.counter,model)
        self.assertEqual(r['trace']['status'],'ok');self.assertEqual(len(model.requests),1)
        payload=json.loads(model.requests[0]['messages'][1]['content'].split('\n',1)[1])
        refs=payload['repository_evidence']
        self.assertEqual({x['path'] for x in refs},{'src/defs.ts','src/types/state.ts','src/consumer.ts'})
        self.assertTrue(all(x['commit']==self.head and x['blob'] for x in refs))
        self.assertEqual(len(r['trace']['tools']),3)

    def test_missing_usage_is_failure_not_an_implicit_retry(self):
        response=reply(dict(findings=[]));response.pop('usage');model=MockModel([response])
        r=run_review(self.repo,self.findings,['src'],self.counter,model)
        self.assertEqual(r['trace']['status'],'fallback');self.assertEqual(len(model.requests),1)
        self.assertEqual(r['trace']['usage_summary']['calls_without_usage'],1)

    def test_revised_finding_ranges_stay_strict(self):
        issue=dict(self.findings['findings'][0],end_line=50)
        r=run_review(self.repo,self.findings,['src'],self.counter,MockModel([reply(dict(findings=[issue]))]))
        self.assertEqual(r['trace']['status'],'fallback');self.assertIn('line range',r['trace']['reason'])

    def test_relative_resolution_cannot_escape_roots(self):
        ctx=RepoContext(self.repo,self.base,self.head,['src'])
        with self.assertRaises(ContextError):module_path(ctx,'src/consumer.ts','../../outside')
