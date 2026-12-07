"""One final evidence-grounded revision of corrective advice; no new discovery stage."""
import types
from adapter import repo_review as original
from adapter import repo_review_imports as onepass
from adapter.repo_review_usage import collect
from adapter.repo_review_full_diff import anchors
from adapter.repo_review_metadata import validate


def run_review(repo,findings,roots,counter,model):
    metadata=[]
    def checked(context,agent,value):return validate(context,agent,value,metadata)
    system=original.SYSTEM+(
        ' Check every recommended corrective call against the complete production usage supplied. '
        'Action creation and execution/dispatch may be distinct: do not recommend an incomplete snippet '
        'that omits a step present in the actual production usage. Keep supported defect mechanisms precise; '
        'do not add speculative remedies or drop existing unknowns merely for lack of context.')
    scope=types.SimpleNamespace(**dict(vars(original),SYSTEM=system,_anchors=anchors,_validate_findings=checked))
    call=types.FunctionType(onepass.run_review.__code__,dict(vars(onepass),original=scope,collect=collect),'run_review')
    result=call(repo,findings,roots,counter,model)
    result['trace'].update(optional_severity_metadata=metadata,revision_policy='Complete corrective advice against actual production calls')
    return result


main=types.FunctionType(original.main.__code__,dict(vars(original),run_review=run_review),'main')
if __name__=='__main__':main()
