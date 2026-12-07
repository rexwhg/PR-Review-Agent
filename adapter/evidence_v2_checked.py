"""V2 transport with explicit candidate-schema failure reporting; frozen v2 stays intact."""
import json
import types

from adapter import evidence_v2_pilot as original
from adapter.evidence_contract_v2 import normalize

REQUIRED='\nEvery candidate MUST contain exactly candidate_id, reason, claims. reason is a required nonempty string even when every claim is unknown. Check every candidate and dimension before returning JSON.'


def review_checked(repo,findings,roots,evidence,inventory,model,counter):
    class Model:
        source=getattr(model,'source','unknown')

        def complete(self,request):
            request['messages'][0]['content']+=REQUIRED
            if counter.count(original.compact(request))>24000:raise ValueError('checked prompt limit exceeded')
            return model.complete(request)

    result=original.review_pilot(repo,findings,roots,evidence,inventory,Model(),counter)
    trace=result['trace'];trace['transport_status']=trace['status'];trace['contract_errors']=[]
    if trace['status']=='ok' and inventory:
        refs={r['candidate_id']:[{k:ref[k] for k in original.REF_FIELDS} for ref in r['references']] for r in evidence}
        rows=json.loads(trace['expanded_response']['choices'][0]['message']['content'])['assessments']
        for row in rows:
            normalized=normalize(row,inventory[row['candidate_id']],refs.get(row['candidate_id'],[]))
            if normalized['reason'].startswith('v2 contract:'):
                trace['contract_errors'].append(dict(candidate_id=row['candidate_id'],reason=normalized['reason']))
        if trace['contract_errors']:
            trace.update(status='contract_error',reason='candidate schema validation failed; safe uncertain output retained')
    trace['contract_checked']=True
    return result


if __name__=='__main__':
    types.FunctionType(original.main.__code__,dict(vars(original),review_pilot=review_checked))()
