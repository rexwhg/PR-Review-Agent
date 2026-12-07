import copy
import unittest
import test_evidence_contract_v2 as fixture
from test_evidence_batch import response
from adapter.evidence_contract_v2 import DIMENSIONS
from adapter.evidence_v2_checked import review_checked,REQUIRED
from adapter.repo_review import MockModel


class CheckedTest(unittest.TestCase):
    def setUp(self):
        fixture.ContractTest.setUp(self)
        for claim in self.row['claims']:
            for name in DIMENSIONS:claim[name]['references']=['r0']

    def run_case(self,row):
        model=MockModel([response([row])])
        result=review_checked(self.repo,self.findings,['src'],self.evidence,self.inventory,model,self.counter)
        self.assertEqual(len(model.requests),1)
        self.assertTrue(model.requests[0]['messages'][0]['content'].endswith(REQUIRED))
        return result

    def test_valid_unknown_is_not_a_schema_error(self):
        row=copy.deepcopy(self.row)
        row['claims'][0]['impact']['status']='unknown'
        result=self.run_case(row)
        self.assertEqual(result['trace']['status'],'ok')
        self.assertEqual(result['evidence'][0]['status'],'uncertain')

    def test_missing_reason_reports_failure_without_retry_or_deletion(self):
        row=copy.deepcopy(self.row);del row['reason']
        result=self.run_case(row)
        self.assertEqual(result['trace']['status'],'contract_error')
        self.assertEqual(result['trace']['transport_status'],'ok')
        expected=copy.deepcopy(self.findings)
        for finding in expected['findings']:finding['producer']=expected['agent']
        self.assertEqual(result['findings'],expected)
        self.assertTrue(result['trace']['contract_errors'])

    def test_bad_dimension_also_reports_contract_error(self):
        row=copy.deepcopy(self.row);del row['claims'][0]['fact']['explanation']
        self.assertEqual(self.run_case(row)['trace']['status'],'contract_error')

    def test_added_prompt_is_counted_before_transport(self):
        class Counter:
            def count(self,text):return 24001 if REQUIRED.strip() in text else 1
        model=MockModel([])
        result=review_checked(self.repo,self.findings,['src'],self.evidence,self.inventory,model,Counter())
        self.assertEqual(model.requests,[])
        self.assertEqual(result['trace']['status'],'fallback')
