"""Bounded Git-object context retrieval and offline replay for PR-Agent findings."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import selectors
import subprocess
import time

MAX_CALLS = 6
MAX_READ_LINES = 200
MAX_SEARCH_LINES = 120
MAX_BYTES = 24000  # Byte cap complements the model-stage token limit.
MAX_BLOB = 256 * 1024
MAX_TREE = 8 * 1024 * 1024
MAX_FILES = 200


class ContextError(ValueError):
    pass


def valid_path(value):
    if not isinstance(value, str) or not value or value.startswith(('/', ':')) or '\\' in value:
        raise ContextError('invalid path')
    parts = value.split('/')
    if any(p.lower() in ('', '.', '..', '.git', 'golden', 'judge') or any(ord(c) < 32 or ord(c) == 127 for c in p) for p in parts):
        raise ContextError('invalid path')
    if str(PurePosixPath(value)) != value:
        raise ContextError('invalid path')
    return value


class RepoContext:
    def __init__(self, repo, base, head, roots):
        self.repo = str(Path(repo).resolve(strict=True))
        self.roots = tuple(valid_path(root) for root in roots)
        if not self.roots:
            raise ContextError('at least one search root is required')
        self.commits = {'base': self._commit(base), 'head': self._commit(head)}
        self.trace = []
        self.used_bytes = 2

    def _git(self, *args, max_output=MAX_TREE):
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_NO_REPLACE_OBJECTS='1', GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1')
        proc = subprocess.Popen(['git', '--no-optional-locks', '--literal-pathspecs', '-c',
                                 'safe.directory=' + self.repo, '-c', 'core.fsmonitor=false',
                                 '-c', 'core.hooksPath=/dev/null', '-C', self.repo, *args],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        data = bytearray()
        deadline = time.monotonic() + 20
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise ContextError('git lookup timed out')
                    chunk = os.read(proc.stdout.fileno(), min(65536, max_output + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > max_output:
                        raise ContextError('git output limit exceeded')
            proc.wait(timeout=max(0.01, deadline - time.monotonic()))
        except (ContextError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
            raise ContextError('git lookup timed out or exceeded output limit') from None
        finally:
            proc.stdout.close()
        if proc.returncode:
            raise ContextError('git object lookup failed')
        return bytes(data)

    def _commit(self, sha):
        if not isinstance(sha, str) or len(sha) != 40 or any(c not in '0123456789abcdef' for c in sha):
            raise ContextError('commit must be a full lowercase SHA')
        self._git('cat-file', '-e', sha + '^{commit}')
        return sha

    def _path(self, value):
        value = valid_path(value)
        if not any(value == root or value.startswith(root + '/') for root in self.roots):
            raise ContextError('path outside allowed roots')
        return value

    def pr_diff_base(self):
        from adapter.diff_locations import effective_base
        return effective_base(self)

    def changed_anchors(self):
        raw = self._git('diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--name-only', '-z',
                        self.pr_diff_base(), self.commits['head'], '--')
        anchors = []
        for encoded in raw.split(b'\0'):
            if not encoded:
                continue
            try:
                path = self._path(encoded.decode('utf-8'))
            except (UnicodeDecodeError, ContextError):
                continue
            entries = self._entries(self.commits['head'], path)
            if len(entries) == 1 and entries[0][3] == path and entries[0][0] in ('100644', '100755'):
                anchors.append(path)
        return sorted(anchors)[:MAX_FILES]

    def _entries(self, commit, path, recursive=False):
        args = ['ls-tree', '-z', '--full-tree']
        if recursive:
            args.append('-r')
        raw = self._git(*args, commit, '--', path)
        result = []
        for entry in raw.split(b'\0'):
            if not entry:
                continue
            meta, name = entry.split(b'\t', 1)
            mode, kind, blob = meta.decode('ascii').split(' ')
            try:
                name = name.decode('utf-8')
            except UnicodeDecodeError:
                raise ContextError('non-UTF-8 path') from None
            result.append((mode, kind, blob, name))
        return result

    def _text(self, entry):
        mode, kind, blob, path = entry
        if mode not in ('100644', '100755') or kind != 'blob':
            raise ContextError('symlink, submodule or non-file denied')
        size = int(self._git('cat-file', '-s', blob, max_output=64))
        if size > MAX_BLOB:
            raise ContextError('blob too large')
        data = self._git('cat-file', 'blob', blob, max_output=MAX_BLOB)
        if any((byte < 32 and byte not in (9, 10, 13)) or byte == 127 for byte in data):
            raise ContextError('binary file denied')
        try:
            return data.decode('utf-8').splitlines()
        except UnicodeDecodeError:
            raise ContextError('non-text file denied') from None

    def _read(self, commit, path, start, end):
        path = self._path(path)
        if type(start) is not int or type(end) is not int or start < 1 or end < start or end - start + 1 > MAX_READ_LINES:
            raise ContextError('invalid line range')
        entries = self._entries(commit, path)
        if len(entries) != 1 or entries[0][3] != path:
            raise ContextError('file not found')
        lines = self._text(entries[0])
        if end > len(lines):
            raise ContextError('line range outside file')
        return [{'commit': commit, 'blob': entries[0][2], 'path': path,
                 'line_count': len(lines), 'start_line': start, 'end_line': end,
                 'text': '\n'.join(lines[start - 1:end])}]

    def _search(self, commit, directory, query):
        directory = self._path(directory)
        if not isinstance(query, str) or not query or len(query.encode('utf-8')) > 256 or '\n' in query or '\r' in query:
            raise ContextError('invalid literal query')
        directory_entry = self._entries(commit, directory)
        if len(directory_entry) != 1 or directory_entry[0][1] != 'tree':
            raise ContextError('search directory not found or not a directory')
        entries = self._entries(commit, directory, recursive=True)
        if len(entries) > MAX_FILES:
            raise ContextError('search file limit exceeded')
        results = []
        for entry in entries:
            if not entry[3].startswith(directory + '/'):
                continue
            try:
                self._path(entry[3])
            except ContextError:
                continue
            try:
                lines = self._text(entry)
            except ContextError as exc:
                if str(exc) in ('symlink, submodule or non-file denied', 'binary file denied', 'non-text file denied'):
                    continue
                raise
            for number, line in enumerate(lines, 1):
                if query in line:
                    results.append({'commit': commit, 'blob': entry[2], 'path': entry[3],
                                    'line_count': len(lines), 'start_line': number,
                                    'end_line': number, 'text': line})
                    if len(results) > MAX_SEARCH_LINES:
                        raise ContextError('search result line limit exceeded')
        return results

    def execute(self, operation):
        if len(self.trace) >= MAX_CALLS:
            self.trace.append({'status': 'rejected', 'reason': 'operation limit exceeded'})
            raise ContextError('operation limit exceeded')
        record = {'operation': operation, 'status': 'rejected'}
        self.trace.append(record)
        try:
            if not isinstance(operation, dict) or operation.get('revision') not in self.commits:
                raise ContextError('invalid operation or revision')
            commit = self.commits[operation['revision']]
            if operation.get('tool') == 'read':
                results = self._read(commit, operation.get('path'), operation.get('start_line'), operation.get('end_line'))
            elif operation.get('tool') == 'search':
                results = self._search(commit, operation.get('directory'), operation.get('query'))
            else:
                raise ContextError('unknown tool')
            size = len(json.dumps(results, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
            if self.used_bytes + size > MAX_BYTES:
                raise ContextError('context byte limit exceeded')
            self.used_bytes += size
            record.update(status='ok', results=results, result_bytes=size)
            return results
        except (ContextError, OSError, ValueError, TypeError) as exc:
            record['reason'] = str(exc)
            raise ContextError(str(exc)) from exc


def replay(repo, findings, operations, roots):
    """Replay synthetic tool selections, preserving baseline on any retrieval failure."""
    if not isinstance(findings, dict) or not isinstance(findings.get('findings'), list):
        raise ContextError('invalid findings')
    if not isinstance(operations, list):
        raise ContextError('operations must be a list')
    try:
        pr = findings['pr']
        context = RepoContext(repo, pr['base'], pr['head'], roots)
        anchors = context.changed_anchors()
    except (ContextError, OSError, KeyError, TypeError, ValueError) as exc:
        return {'status': 'fallback', 'reason': str(exc), 'findings': findings,
                'context': [], 'trace': [], 'anchors': [], 'context_bytes': 0}
    output = []
    try:
        for operation in operations:
            output.extend(context.execute(operation))
    except ContextError as exc:
        return {'status': 'fallback', 'reason': str(exc), 'findings': findings,
                'context': [], 'trace': context.trace, 'anchors': anchors, 'context_bytes': context.used_bytes}
    return {'status': 'ok', 'findings': findings, 'context': output, 'trace': context.trace,
            'anchors': anchors, 'context_bytes': context.used_bytes}


def main():
    parser = argparse.ArgumentParser(description='Offline mock replay; never calls a model')
    parser.add_argument('--repo', required=True)
    parser.add_argument('--findings', required=True)
    parser.add_argument('--operations', required=True, help='synthetic JSON operations')
    parser.add_argument('--root', action='append', required=True)
    parser.add_argument('--output', required=True, help='new JSON sidecar; never overwrites baseline')
    args = parser.parse_args()
    findings = json.loads(Path(args.findings).read_text())
    operations = json.loads(Path(args.operations).read_text())
    output = replay(args.repo, findings, operations, args.root)
    with open(args.output, 'x', encoding='utf-8') as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    print(f"status={output['status']} operations={len(output['trace'])}")


if __name__ == '__main__':
    main()
