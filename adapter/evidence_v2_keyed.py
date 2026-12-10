"""Use required candidate/claim keys on the wire, then validate the unchanged contract."""
import copy
import json
import types
from adapter import evidence_v2_pilot as pilot
from adapter.evidence_v2_checked import review_checked
from adapter.evidence_v2_schema import obj,DIMENSION
from adapter.repo_review import compact


def review_keyed(repo,findings,roots,evidence,inventory,model,counter):
    schema=obj(dict(assessments=obj({identity:obj(dict(reason=dict(type='string'),
        claims=obj({claim['claim_id']:obj({d:DIMENSION for d in ('fact','trigger','impact','counterevidence')})
            for claim in claims}))) for identity,claims in inventory.items()})))
    wire=dict(request=None,response=None)
    class KeyedModel:
        source=model.source
        def complete(self,request):
            request['messages'][0]['content']+='\nWIRE FORMAT OVERRIDE: assessments is an OBJECT keyed by each candidate_id; each row has reason and claims. claims is an OBJECT keyed by EVERY inventoried claim_id. Do not repeat candidate_id/claim_id inside the values. All keys in the supplied schema are mandatory. Dimension fields remain unchanged.'
            request['response_format']=dict(type='json_schema',json_schema=dict(name='keyed_candidate_evidence',strict=True,schema=schema))
            if counter.count(compact(request))>24000:raise ValueError('keyed schema input limit')
            wire['request']=copy.deepcopy(request)
            response=model.complete(request);wire['response']=copy.deepcopy(response)
            answer=json.loads(response['choices'][0]['message']['content'])
            if set(answer)!={'assessments'} or not isinstance(answer['assessments'],dict):raise ValueError('invalid keyed root')
            if set(answer['assessments'])!=set(inventory):raise ValueError('keyed candidate coverage mismatch')
            rows=[]
            for identity,claims in inventory.items():
                row=answer['assessments'][identity]
                if set(row)!={'reason','claims'} or not isinstance(row['claims'],dict):raise ValueError('invalid keyed row')
                if set(row['claims'])!={c['claim_id'] for c in claims}:raise ValueError('keyed claim coverage mismatch')
                rows.append(dict(candidate_id=identity,reason=row['reason'],claims=[dict(claim_id=c['claim_id'],**row['claims'][c['claim_id']]) for c in claims]))
            normalized=copy.deepcopy(response);normalized['choices'][0]['message']['content']=compact(dict(assessments=rows))
            return normalized
    result=review_checked(repo,findings,roots,evidence,inventory,KeyedModel(),counter)
    result['trace'].update(structured_wire_request=wire['request'],structured_wire_response=wire['response'],
        wire_contract='required candidate/claim object keys; converted losslessly to original complete v2 contract')
    return result


if __name__=='__main__':
    types.FunctionType(pilot.main.__code__,dict(vars(pilot),review_pilot=review_keyed))()
