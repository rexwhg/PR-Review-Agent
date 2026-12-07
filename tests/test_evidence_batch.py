import copy
import json
import unittest

from adapter.evidence_batch import review_batch
from adapter.evidence_verify import candidate_ids
from adapter.repo_review import MockModel, TokenCounter
from test_evidence_verify import EvidenceTest


def response(rows):
    return {'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'assessments':rows})}}],
            'usage':{'prompt_tokens':100,'completion_tokens':50}}


class BatchTest(unittest.TestCase):
    def setUp(self):
        EvidenceTest.setUp(self)
        first=self.findings['findings'][0]
        self.findings['findings']=[{**first,'message':f'synthetic candidate {i}'} for i in range(3)]
        ids=candidate_ids(self.findings)
        self.rows=[{**copy.deepcopy(self.assessment),'candidate_id':i} for i in ids]
        self.rows[1]['status']='uncertain'
        self.rows[2].update(status='rejected',counterevidence='synthetic counterevidence')
        self.evidence=[{'candidate_id':i,'references':copy.deepcopy(self.assessment['references']),
                        'status':'SHOULD_NOT_BE_SENT','golden':'REFERENCE_SECRET_SENTINEL'} for i in ids]
        self.counter=TokenCounter('configs/tokenizer-v41/tokenizer.json')

    def run_batch(self, replies):
        model=MockModel(replies)
        result=review_batch(self.repo,self.findings,['src'],self.evidence,model,self.counter)
        return result,model

    def test_one_call_all_states_and_filtered_input(self):
        result,model=self.run_batch([response(self.rows)])
        self.assertEqual(result['trace']['status'],'ok')
        self.assertEqual(len(model.requests),1)
        self.assertEqual([r['status'] for r in result['evidence']],['verified','uncertain','rejected'])
        self.assertEqual(len(result['findings']['findings']),2)
        request=json.dumps(model.requests)
        self.assertNotIn('REFERENCE_SECRET_SENTINEL',request)
        self.assertNotIn('SHOULD_NOT_BE_SENT',request)
        self.assertIn('needle new',request)

    def test_missing_evidence_and_counterevidence_keep_candidates(self):
        self.evidence=[]
        for row in self.rows: row['references']=[]
        result,_=self.run_batch([response(self.rows)])
        self.assertEqual([r['status'] for r in result['evidence']],['uncertain']*3)
        self.assertEqual(len(result['findings']['findings']),3)
        self.evidence=[{'candidate_id':r['candidate_id'],'references':self.assessment['references']} for r in self.rows]
        self.rows[2]['counterevidence']=''
        result,_=self.run_batch([response(self.rows)])
        self.assertEqual(result['evidence'][2]['status'],'uncertain')

    def test_errors_bad_ids_usage_and_truncation_fall_back_without_retry(self):
        bad_usage=response(self.rows);bad_usage.pop('usage')
        truncated=response(self.rows);truncated['choices'][0]['finish_reason']='length'
        extra=copy.deepcopy(self.rows);extra[0]['golden']='forbidden'
        for reply in [{'raise_error':True},bad_usage,truncated,response(self.rows[:2]),
                      response([self.rows[0]]*3),response(extra),{'choices':[]}]:
            result,model=self.run_batch([reply])
            self.assertEqual(result['trace']['status'],'fallback')
            self.assertEqual(len(model.requests),1)
            self.assertEqual(len(result['findings']['findings']),3)
            self.assertTrue(all(r['status']=='uncertain' for r in result['evidence']))

    def test_unsupplied_citation_and_invalid_input_cannot_reject(self):
        self.rows[2]['references'][0]['commit']=self.base
        result,_=self.run_batch([response(self.rows)])
        self.assertEqual(result['evidence'][2]['status'],'uncertain')
        self.evidence[0]['references'][0]['blob']='0'*40
        result,model=self.run_batch([])
        self.assertEqual(result['trace']['status'],'fallback')
        self.assertEqual(model.requests,[])

    def test_empty_candidates_need_no_call(self):
        self.findings['findings']=[]
        result,model=self.run_batch([])
        self.assertEqual(result['trace']['status'],'ok')
        self.assertEqual(result['trace']['calls'],0)
        self.assertEqual(model.requests,[])


if __name__=='__main__':
    unittest.main()
