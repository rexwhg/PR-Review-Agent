"""Constrain D transport JSON while retaining the complete conservative contract."""
import types
from adapter import evidence_v2_pilot as pilot
from adapter.evidence_v2_checked import review_checked
from adapter.repo_review import compact


def obj(properties):
    return dict(type='object',properties=properties,required=list(properties),additionalProperties=False)


DIMENSION=obj(dict(status=dict(type='string',enum=['supported','refuted','unknown']),
    explanation=dict(type='string'),references=dict(type='array',items=dict(type='string'))))
CLAIM=obj(dict(claim_id=dict(type='string'),**{d:DIMENSION for d in ('fact','trigger','impact','counterevidence')}))
ROW=obj(dict(candidate_id=dict(type='string'),reason=dict(type='string'),claims=dict(type='array',items=CLAIM)))
FORMAT=dict(type='json_schema',json_schema=dict(name='candidate_evidence',strict=True,
    schema=obj(dict(assessments=dict(type='array',items=ROW)))))


def review_schema(repo,findings,roots,evidence,inventory,model,counter):
    class SchemaModel:
        source=model.source
        def complete(self,request):
            request['response_format']=FORMAT
            if counter.count(compact(request))>24000:raise ValueError('schema prompt exceeds input limit')
            return model.complete(request)
    result=review_checked(repo,findings,roots,evidence,inventory,SchemaModel(),counter)
    result['trace']['structured_output_request']='json_schema strict; existing dimension/citation/coverage checks retained'
    return result


if __name__=='__main__':
    types.FunctionType(pilot.main.__code__,dict(vars(pilot),review_pilot=review_schema))()
