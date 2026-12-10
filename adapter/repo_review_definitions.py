"""C iteration: require located API definitions before attributing behavior."""
import types

from adapter import repo_review as original
from adapter.repo_review_causal import CAUSAL

DEFINITIONS = (' A search hit locates code; it does not establish the enclosing branch or API semantics. '
    'During selection, follow repository-defined callees or callable values to their type/definition '
    'and a production usage, then read the small relevant ranges before revision. Prioritize those '
    'reads over additional broad searches. Check whether the invocation itself uses the declared API '
    'correctly before attributing downstream effects to it. Distinguish state variables and actions '
    'by their implementation, not similar names. Do not claim to have checked a definition that is '
    'absent from supplied read results. Use located contradictions to correct or remove a claim; '
    'mere missing context is still not grounds for automatic deletion.')

run_review = types.FunctionType(original.run_review.__code__,
    dict(vars(original), SYSTEM=original.SYSTEM + CAUSAL + DEFINITIONS), 'run_review')
main = types.FunctionType(original.main.__code__,
    dict(vars(original), run_review=run_review), 'main')

if __name__ == '__main__':
    main()
