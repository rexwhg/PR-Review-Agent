"""Keep finding ranges strict; normalize bounded tool reads ending past EOF."""
import types

from adapter import repo_review as original
from adapter.repo_context import RepoContext, ContextError, MAX_READ_LINES
from adapter.repo_review_causal import CAUSAL
from adapter.repo_review_definitions import DEFINITIONS


class EofContext(RepoContext):
    def execute(self, operation):
        effective = operation
        if isinstance(operation, dict) and operation.get('tool') == 'read':
            start, end = operation.get('start_line'), operation.get('end_line')
            if type(start) is int and type(end) is int and 1 <= start <= end and end-start+1 <= MAX_READ_LINES:
                try:
                    commit = self.commits[operation['revision']]
                    path = self._path(operation['path'])
                    entries = self._entries(commit, path)
                    if len(entries) == 1 and entries[0][3] == path:
                        length = len(self._text(entries[0]))
                        if start <= length < end:
                            effective = dict(operation, end_line=length)
                except (ContextError, KeyError, OSError, ValueError, TypeError):
                    pass  # The unchanged executor records and rejects these cases.
        result = super().execute(effective)
        if effective is not operation:
            self.trace[-1].update(requested_operation=operation, read_end_clipped_to_eof=True)
        return result


run_review = types.FunctionType(original.run_review.__code__, dict(vars(original),
    RepoContext=EofContext, SYSTEM=original.SYSTEM + CAUSAL + DEFINITIONS), 'run_review')
main = types.FunctionType(original.main.__code__, dict(vars(original), run_review=run_review), 'main')

if __name__ == '__main__':
    main()
