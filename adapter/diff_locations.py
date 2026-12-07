"""PR merge-base diff and explicit old/new hunk coordinates; no semantic verdict."""
import re

from adapter.repo_context import ContextError, valid_path


def effective_base(context):
    bases = context._git('merge-base', '--all', context.commits['base'],
                         context.commits['head'], max_output=256).decode().split()
    if len(bases) != 1:
        raise ContextError('PR diff requires one unambiguous merge-base')
    return context._commit(bases[0])


def parse_hunks(patch):
    """Deleted lines have no HEAD counterpart; additions have no old counterpart."""
    rows = []
    old = new = None
    for line in patch.splitlines():
        match = re.match(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', line)
        if match:
            old, new = int(match[1]), int(match[3])
            continue
        if old is None or line.startswith('\\ No newline'):
            continue
        if line.startswith('-'):
            rows.append(dict(kind='deleted', old_line=old, new_line=None, text=line[1:]))
            old += 1
        elif line.startswith('+'):
            rows.append(dict(kind='added', old_line=None, new_line=new, text=line[1:]))
            new += 1
        elif line.startswith(' '):
            rows.append(dict(kind='context', old_line=old, new_line=new, text=line[1:]))
            old += 1
            new += 1
    return rows


def changes(context):
    base = effective_base(context)
    parts = context._git('diff', '--no-ext-diff', '--no-textconv', '--find-renames',
                         '--name-status', '-z', base, context.commits['head'], '--').decode().split('\0')
    files, index = [], 0
    while index < len(parts) and parts[index]:
        status = parts[index]
        index += 1
        first = valid_path(parts[index]); index += 1
        if status.startswith(('R', 'C')):
            second = valid_path(parts[index]); index += 1
            old, new = first, second
        else:
            old, new = (None if status == 'A' else first), (None if status == 'D' else first)
        files.append(dict(status=status, old_path=old, new_path=new))
    return base, files


def file_diff(context, path):
    path = context._path(path)
    base, files = changes(context)
    selected = next((f for f in files if path in (f['old_path'], f['new_path'])), None)
    paths = list(dict.fromkeys(p for p in (selected['old_path'], selected['new_path']) if p)) if selected else [path]
    # Both sides of a rename must be within the caller's allowed roots.
    for p in paths:
        context._path(p)
    raw = context._git('diff', '--no-ext-diff', '--no-textconv', '--no-color', '--find-renames',
                        '--unified=3', base, context.commits['head'], '--', *paths, max_output=128*1024)
    text = raw.decode('utf-8')
    return dict(base=context.commits['base'], effective_base=base, head=context.commits['head'],
                file=selected, lines=parse_hunks(text), patch=text,
                semantic_support=None, coordinate_system='merge-base/HEAD')


def locate(context, path, start, end, side='head'):
    if side not in ('head', 'old'):
        raise ContextError('side must be head or old')
    path = context._path(path)
    commit = context.commits['head'] if side == 'head' else effective_base(context)
    reference = context._read(commit, path, start, end)[0]
    result = dict(location_valid=True, reference={k: reference[k] for k in
                  ('commit','blob','path','start_line','end_line')}, semantic_support=None,
                  diff_relation=None, side=side)
    try:
        diff = file_diff(context, path)
        key = 'new_line' if side == 'head' else 'old_line'
        rows = [r for r in diff['lines'] if r[key] is not None and start <= r[key] <= end]
        result.update(effective_base=diff['effective_base'], file=diff['file'], mapped_lines=rows,
                      diff_relation='changed_lines' if any(r['kind'] != 'context' for r in rows)
                      else 'changed_file' if diff['file'] else 'unchanged_file')
    except (ContextError, UnicodeError) as error:
        result['diagnostic_error'] = str(error)
    return result
