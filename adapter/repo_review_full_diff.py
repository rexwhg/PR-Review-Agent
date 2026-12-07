"""Restore complete small-PR change hunks without altering the model or evidence plan."""
import types

from adapter import repo_review as original
from adapter import repo_review_discovery as discovery
from adapter.repo_review_usage import collect
from adapter.repo_context import ContextError


def anchors(context):
    result=[];remaining=12000
    for path in context.changed_anchors()[:20]:
        if remaining<=0:break
        try:
            text=context._git('diff','--no-ext-diff','--no-textconv','--no-color','--unified=2',
                context.commits['base'],context.commits['head'],'--',path,max_output=128*1024).decode('utf-8')
        except (ContextError,UnicodeDecodeError):
            text=''
        excerpt=text[:min(remaining,6000)];remaining-=len(excerpt)
        result.append(dict(path=path,diff_excerpt=excerpt,truncated=len(excerpt)<len(text),total_diff_characters=len(text)))
    return result


scope=types.SimpleNamespace(**dict(vars(original),_anchors=anchors))
run_review=types.FunctionType(discovery.run_review.__code__,dict(vars(discovery),original=scope,collect=collect),'run_review')
main=types.FunctionType(original.main.__code__,dict(vars(original),run_review=run_review),'main')

if __name__=='__main__':main()
