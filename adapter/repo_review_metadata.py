"""Export known optional severity metadata separately; retain strict finding validation."""
import types

from adapter import repo_review as original
from adapter import repo_review_discovery as discovery
from adapter.repo_review_full_diff import anchors
from adapter.repo_review_usage import collect


def validate(context,agent,value,metadata):
    if not isinstance(value,list):raise ValueError('invalid revised findings')
    normalized=[]
    for index,item in enumerate(value):
        if not isinstance(item,dict):raise ValueError('invalid finding')
        copy=dict(item)
        if 'severity' in copy:
            severity=copy.pop('severity')
            if severity not in ('low','medium','high'):raise ValueError('invalid optional severity')
            metadata.append(dict(index=index,severity=severity))
        normalized.append(copy)
    return original._validate_findings(context,agent,normalized)


def run_review(repo,findings,roots,counter,model):
    metadata=[]
    def checked(context,agent,value):return validate(context,agent,value,metadata)
    scope=types.SimpleNamespace(**dict(vars(original),_anchors=anchors,_validate_findings=checked))
    run=types.FunctionType(discovery.run_review.__code__,dict(vars(discovery),original=scope,collect=collect),'run_review')
    result=run(repo,findings,roots,counter,model)
    result['trace']['optional_severity_metadata']=metadata
    result['trace']['export_policy']='Known severity values saved separately; all required fields, extra unknown fields and Git ranges remain strict'
    return result


main=types.FunctionType(original.main.__code__,dict(vars(original),run_review=run_review),'main')

if __name__=='__main__':main()
