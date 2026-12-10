"""Convert PR-Agent's structured review to ReviewBench findings."""
from pathlib import Path, PurePosixPath
from subprocess import run as run_git


def convert(data, pr, agent, repo):
    issues = data['review']['key_issues_to_review']
    if not isinstance(issues, list):
        raise ValueError('key_issues_to_review is not a list')
    findings = []
    root = Path(repo).resolve()
    for issue in issues:
        file = issue['relevant_file'].strip()
        path = PurePosixPath(file)
        if not file or path.is_absolute() or '..' in path.parts or str(path) != file or '\\' in file:
            raise ValueError(f'invalid path: {file!r}')
        target = (root / file).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError(f'file missing or outside checkout: {file}')
        start, end = issue['start_line'], issue['end_line']
        if type(start) is not int or type(end) is not int or not 1 <= start <= end:
            raise ValueError(f'invalid line range: {file}')
        with target.open('rb') as f:
            count = sum(1 for _ in f)
        if end > count:
            raise ValueError(f'line range outside file: {file}')
        if 'head' in pr:
            def git(*args):
                result = run_git(['git', '-C', str(root), *args], capture_output=True, check=True)
                return result.stdout
            entry = git('ls-tree', '-z', pr['head'], '--', file)
            parts = entry.split(b'\t', 1)
            if (len(parts) != 2 or not parts[0].startswith((b'100644 blob ', b'100755 blob '))
                    or parts[1] != file.encode() + b'\0'):
                raise ValueError(f'file is not a regular file at head: {file}')
            content_at_head = git('show', f'{pr["head"]}:{file}')
            head_lines = content_at_head.count(b'\n') + bool(content_at_head and not content_at_head.endswith(b'\n'))
            if b'\0' in content_at_head or end > head_lines:
                raise ValueError(f'line range outside file at head: {file}')
        content = issue['issue_content'].strip()
        if not content:
            raise ValueError('empty issue content')
        header = issue.get('issue_header', '').strip()
        findings.append(dict(file=file, start_line=start, end_line=end,
                             message=f'{header}: {content}' if header else content, producer=agent))
    return dict(pr=pr, agent=agent, findings=findings)
