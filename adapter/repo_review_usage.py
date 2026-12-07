"""Retrieve a production action-call idiom instead of inferring it from names."""
import posixpath
from pathlib import PurePosixPath
import re
import types

from adapter import repo_review as original
from adapter import repo_review_discovery as discovery
from adapter.repo_review_imports import module_path
from adapter.repo_context import MAX_READ_LINES


def collect(context, candidates, counter):
    diff=context._git('diff','--no-ext-diff','--no-textconv','--unified=0',context.commits['base'],context.commits['head']).decode()
    paths=[];actions=[];importer=None
    for line in diff.splitlines():
        if line.startswith('+++ b/'):importer=line[6:]
        elif importer and not re.search(r'\.(test|spec)\.',importer) and line.startswith('+'):
            match=re.search(r"^\+import .*?from ['\"]([^'\"]+)['\"]",line)
            if match:
                path=module_path(context,importer,match[1])
                if path and path not in paths:paths.append(path)
            actions.extend(re.findall(r"\b\w+\(\s*['\"]([A-Za-z_]\w*)['\"]\s*\)",line))
    paths=paths[:2]
    if not paths or not actions:raise ValueError('no supported changed-import/action-call profile')
    scope=posixpath.commonpath([str(PurePosixPath(p).parent) for p in paths])
    first='\n'.join(context._text(context._entries(context.commits['head'],paths[0])[0]))
    match=re.search(r"import type .*?from ['\"]([^'\"]+)['\"]",first)
    if match:
        child=module_path(context,paths[0],match[1])
        if child and child not in paths:paths.append(child)
    evidence=[]
    def read(path,start=1,end=None):
        length=len(context._text(context._entries(context.commits['head'],path)[0]))
        evidence.extend(context.execute(dict(tool='read',revision='head',path=path,start_line=start,
            end_line=min(length,end or start+MAX_READ_LINES-1))))
    for path in paths:read(path)
    if candidates:
        item=candidates[0];read(item['file'],max(1,item['start_line']-20),item['end_line']+20)
    hits=context.execute(dict(tool='search',revision='head',directory=scope,query='.'+actions[0]+'('))
    evidence.extend(hits)
    hit=hits[0];read(hit['path'],max(1,hit['start_line']-10),hit['end_line']+12)
    if counter.count(original.compact(evidence))>original.MAX_CONTEXT_TOKENS:
        raise ValueError('usage evidence token limit exceeded')
    return evidence


run_review=types.FunctionType(discovery.run_review.__code__,dict(vars(discovery),collect=collect),'run_review')
main=types.FunctionType(original.main.__code__,dict(vars(original),run_review=run_review),'main')

if __name__=='__main__':main()
