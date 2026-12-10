"""C-only prompt intervention; frozen retrieval and validation remain unchanged."""
import types

from adapter import repo_review as original

CAUSAL = (' Trace each alleged bug from a current production caller through its branch and '
          'preconditions to an observable bad result. Select narrow caller/guard/consumer ranges '
          'that can establish or contradict that chain, rather than rereading only the changed lines. '
          'Check documented intent and alternative explanations. Redundant code, a possible future '
          'edit, and requests to confirm behavior alone do not establish a current bug. In revision '
          'state the evidenced trigger, behavior and impact precisely; do not manufacture certainty '
          'or rewrite solely to create differences. Missing evidence alone is not counterevidence '
          'and must not automatically delete an existing candidate.')

run_review = types.FunctionType(original.run_review.__code__,
    dict(vars(original), SYSTEM=original.SYSTEM + CAUSAL), 'run_review')
main = types.FunctionType(original.main.__code__,
    dict(vars(original), run_review=run_review), 'main')

if __name__ == '__main__':
    main()
