import copy
import json
import unittest

import test_evidence_verify as fixture
from test_evidence_batch import response
from adapter.evidence_contract_v2 import DIMENSIONS, review_strict_batch
from adapter.repo_review import MockModel, TokenCounter


class ContractTest(unittest.TestCase):
    def setUp(self):
        fixture.EvidenceTest.setUp(self)
        refs=copy.deepcopy(self.assessment['references'])
        self.evidence=[dict(candidate_id=self.identity,references=refs,golden='REFERENCE_SECRET_SENTINEL')]
        self.inventory={self.identity:[dict(claim_id='first',text='synthetic behavior and consequence'),
                                      dict(claim_id='second',text='independent synthetic compound assertion')]}
        dimensions={k:dict(status='supported',explanation='synthetic located evidence',references=refs)
                    for k in DIMENSIONS}
        dimensions['counterevidence']['status']='refuted'
        self.row=dict(candidate_id=self.identity,reason='synthetic assessment',
                      claims=[dict(claim_id=c['claim_id'],**copy.deepcopy(dimensions))
                              for c in self.inventory[self.identity]])
        self.counter=TokenCounter('configs/tokenizer-v41/tokenizer.json')

    def run_case(self, reply=None):
        model=MockModel([reply if reply is not None else response([self.row])])
        result=review_strict_batch(self.repo,self.findings,['src'],self.evidence,self.inventory,model,self.counter)
        return result,model

    def test_complete_chain_and_raw_reply_are_preserved(self):
        reply=response([self.row]); result,model=self.run_case(reply)
        self.assertEqual(result['trace']['status'],'ok')
        self.assertEqual(result['evidence'][0]['status'],'verified')
        self.assertEqual(result['trace']['raw_response'],reply)
        self.assertEqual(result['trace']['request'],model.requests[0])
        request=json.dumps(model.requests)
        self.assertNotIn('REFERENCE_SECRET_SENTINEL',request)
        payload=json.loads(model.requests[0]['messages'][1]['content'])
        self.assertEqual(payload['candidates'][0]['claims'],self.inventory[self.identity])

    def test_each_unknown_dimension_prevents_verified(self):
        for name in DIMENSIONS:
            with self.subTest(dimension=name):
                row=copy.deepcopy(self.row)
                row['claims'][0][name].update(status='unknown',references=[],explanation='not established')
                result,_=self.run_case(response([row]))
                self.assertEqual(result['evidence'][0]['status'],'uncertain')
                self.assertEqual(len(result['findings']['findings']),1)

    def test_partial_refutation_preserves_compound_candidate(self):
        self.row['claims'][1]['fact']['status']='refuted'
        self.row['claims'][1]['counterevidence']['status']='supported'
        result,_=self.run_case()
        self.assertEqual(result['evidence'][0]['status'],'uncertain')
        self.assertEqual(len(result['findings']['findings']),1)

    def test_only_all_claims_refuted_with_located_counterevidence_remove(self):
        for c in self.row['claims']:
            c['trigger']['status']='refuted'
            c['counterevidence']['status']='supported'
        result,_=self.run_case()
        self.assertEqual(result['evidence'][0]['status'],'rejected')
        self.assertEqual(result['findings']['findings'],[])
        self.row['claims'][1]['counterevidence']['references']=[]
        result,_=self.run_case()
        self.assertEqual(result['evidence'][0]['status'],'uncertain')
        self.assertEqual(len(result['findings']['findings']),1)

    def test_contradiction_without_primary_refutation_cannot_remove(self):
        for c in self.row['claims']: c['counterevidence']['status']='supported'
        result,_=self.run_case()
        self.assertEqual(result['evidence'][0]['status'],'uncertain')

    def test_omitted_duplicate_and_malformed_claims_are_uncertain(self):
        rows=[]
        missing=copy.deepcopy(self.row); missing['claims'].pop(); rows.append(missing)
        duplicate=copy.deepcopy(self.row); duplicate['claims'][1]=duplicate['claims'][0]; rows.append(duplicate)
        for name in DIMENSIONS:
            for change in ({'explanation':''},{'references':[]},{'status':True},{'extra':'field'}):
                bad=copy.deepcopy(self.row); bad['claims'][0][name].update(change); rows.append(bad)
        for row in rows:
            with self.subTest(row=row):
                result,model=self.run_case(response([row]))
                self.assertEqual(result['evidence'][0]['status'],'uncertain')
                self.assertEqual(len(model.requests),1)

    def test_unsupplied_citation_cannot_verify_or_reject(self):
        self.row['claims'][0]['impact']['references'][0]['blob']='0'*40
        result,_=self.run_case()
        self.assertEqual(result['evidence'][0]['status'],'uncertain')

    def test_bad_candidate_does_not_change_another_candidates_decision(self):
        from adapter.evidence_verify import candidate_ids
        self.findings['findings'].append({**self.findings['findings'][0],'message':'another synthetic finding'})
        other=candidate_ids(self.findings)[1]
        self.inventory[other]=copy.deepcopy(self.inventory[self.identity])
        self.evidence.append(dict(candidate_id=other,references=[]))
        row=copy.deepcopy(self.row); row['candidate_id']=other
        result,_=self.run_case(response([self.row,row]))
        self.assertEqual([r['status'] for r in result['evidence']],['verified','uncertain'])
        self.assertEqual(len(result['findings']['findings']),2)

    def test_protocol_errors_keep_candidates_without_retry(self):
        no_usage=response([self.row]); no_usage.pop('usage')
        truncated=response([self.row]); truncated['choices'][0]['finish_reason']='length'
        legacy=response([self.assessment])
        for reply in ({'raise_error':True},no_usage,truncated,response([]),response([self.row]*2),legacy):
            result,model=self.run_case(reply)
            self.assertEqual(result['trace']['status'],'ok' if reply is legacy else 'fallback')
            self.assertEqual(result['evidence'][0]['status'],'uncertain')
            self.assertEqual(len(result['findings']['findings']),1)
            self.assertEqual(len(model.requests),1)

    def test_invalid_inventory_and_over_limit_never_call_model(self):
        inventory=copy.deepcopy(self.inventory)
        for bad in ({},{self.identity:[]},{self.identity:[inventory[self.identity][0]]*2}):
            self.inventory=bad
            result,model=self.run_case()
            self.assertEqual(result['trace']['status'],'fallback')
            self.assertEqual(model.requests,[])
            self.assertEqual(result['trace']['calls'],0)
        self.inventory=inventory
        self.inventory[self.identity][0]['text']='oversized claim '*30000
        result,model=self.run_case()
        self.assertEqual(result['trace']['status'],'fallback')
        self.assertEqual(model.requests,[])
        self.assertEqual(result['trace']['calls'],0)

    def test_empty_findings_need_no_call(self):
        self.findings['findings']=[]; self.inventory={}; self.evidence=[]
        result,model=self.run_case()
        self.assertEqual(result['trace']['status'],'ok')
        self.assertEqual(model.requests,[])


if __name__=='__main__':
    unittest.main()
