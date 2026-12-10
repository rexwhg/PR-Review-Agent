import copy
import unittest

from adapter.evidence_verify import candidate_ids, verify
from adapter.repo_context import RepoContext
import test_repo_context as fixture


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        fixture.RepoContextTest.setUp(self)
        self.findings['pr'].update(repo='https://github.com/example/repo', pr_number=1)
        self.findings['findings'] = [{'file':'src/code.txt','start_line':1,'end_line':2,'message':'synthetic candidate'}]
        self.identity = candidate_ids(self.findings)[0]
        ref = RepoContext(self.repo,self.base,self.head,['src'])._read(self.head,'src/code.txt',1,2)[0]
        self.assessment = dict(candidate_id=self.identity,status='verified',reason='synthetic static review',
                               trigger='condition',behavior='code behavior',impact='effect',counterevidence='',
                               references=[{k:ref[k] for k in ('commit','blob','path','start_line','end_line')}])

    def run_case(self, assessments):
        return verify(self.repo,self.findings,['src'],assessments)

    def test_verified_and_missing_assessment(self):
        self.assertEqual(self.run_case([self.assessment])['evidence'][0]['status'],'verified')
        result = self.run_case([])
        self.assertEqual(result['evidence'][0]['status'],'uncertain')
        self.assertEqual(len(result['findings']['findings']),1)

    def test_rejection_requires_located_counterevidence(self):
        self.assessment['status']='rejected'
        self.assertEqual(self.run_case([self.assessment])['evidence'][0]['status'],'uncertain')
        self.assessment['counterevidence']='synthetic counterevidence explained by referenced code'
        result=self.run_case([self.assessment])
        self.assertEqual(result['evidence'][0]['status'],'rejected')
        self.assertEqual(result['findings']['findings'],[])
        self.assertEqual(len(result['evidence']),1)

    def test_bad_citations_and_incomplete_chain_keep_candidate(self):
        for field,value in [('blob','0'*40),('commit','0'*40),('path','src/golden/answers'),('end_line',999)]:
            assessment=copy.deepcopy(self.assessment)
            assessment['references'][0][field]=value
            result=self.run_case([assessment])
            self.assertEqual(result['evidence'][0]['status'],'uncertain')
            self.assertEqual(len(result['findings']['findings']),1)
        self.assessment['impact']=''
        self.assertEqual(self.run_case([self.assessment])['evidence'][0]['status'],'uncertain')

    def test_ids_ignore_order_and_disambiguate_duplicates(self):
        other={**self.findings['findings'][0],'message':'other'}
        original=self.findings['findings'][0]
        self.findings['findings']=[original,other,original]
        ids=candidate_ids(self.findings)
        self.assertEqual(len(set(ids)),3)
        self.findings['findings']=[other,original,original]
        self.assertEqual(set(candidate_ids(self.findings)),set(ids))

    def test_duplicate_decisions_extra_evaluation_fields_and_repo_failure(self):
        for decisions in [[self.assessment,self.assessment],[{**self.assessment,'golden':'forbidden'}]]:
            result=self.run_case(decisions)
            self.assertEqual(result['evidence'][0]['status'],'uncertain')
        result=verify(self.repo/'missing',self.findings,['src'],[self.assessment])
        self.assertEqual(result['evidence'][0]['status'],'uncertain')


if __name__=='__main__':
    unittest.main()
