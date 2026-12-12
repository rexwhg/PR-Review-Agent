"""Compare revision inputs after an empty second selection. No inference or scores."""
import ast
import hashlib
import json
from pathlib import Path

from adapter.repo_review import MockModel, TokenCounter, TOKENIZER_SHA256, compact, run_review

ROOT = Path(__file__).resolve().parents[1]


def patched_call(text):
    """Find one literal patch target also called via an imported module alias."""
    tree = ast.parse(text)
    imports = {a.asname or a.name: a.name for n in tree.body if isinstance(n, ast.Import)
               for a in n.names if a.asname or '.' not in a.name}
    patches, calls = set(), set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        fn = node.func
        if fn.attr == 'patch' and node.args and isinstance(node.args[0], ast.Constant):
            patches.add(node.args[0].value)
        if isinstance(fn.value, ast.Name) and fn.value.id in imports:
            calls.add(f'{imports[fn.value.id]}.{fn.attr}')
    targets = patches & calls
    if len(targets) != 1:
        raise ValueError('expected one unambiguous patch/call spelling')
    return targets.pop()


def mock_reply(payload):
    return dict(choices=[dict(finish_reason='stop', message=dict(content=compact(payload)))],
                usage=dict(prompt_tokens=0, completion_tokens=0))


def measure(repo, inputs, roots, counter, selections, expected, *, runner=run_review):
    # An empty transport stub terminates the mock. Only the *request* is measured.
    model = MockModel([*selections, mock_reply({'findings': []})])
    trace = runner(repo, inputs, roots, counter, model)['trace']
    if trace['status'] != 'ok':
        raise ValueError(f"replay failed: {trace['reason']}")
    if len(model.requests) != 3 or model.requests[:len(expected)] != expected:
        raise ValueError('archived request mismatch')
    request = model.requests[-1]
    return dict(tools=trace['tools'], context_tokens=trace['context_tokens'],
                result_bytes=sum(t['result_bytes'] for t in trace['tools']),
                estimated_serialized_tokens=trace['model_calls'][-1]['estimated_serialized_tokens'],
                request_sha256=hashlib.sha256(compact(request).encode()).hexdigest())


def searches(row, roots):
    target = patched_call(row['text'])
    symbol = target.rsplit('.', 1)[1]
    path = Path(row['path'])
    directory = max((r for r in roots if row['path'].startswith(r + '/')), key=len)
    plans = [('definition', directory, f'def {symbol}('), ('references', directory, symbol)]
    # The narrow arm tests the src/<package> layout. Never expand the allowed roots.
    src = next((p for p in path.parents if p.name == 'src' and p.is_relative_to(directory)), None)
    if src:
        plans.append(('package', str(src / target.split('.')[0]), symbol))
    return target, plans


def compare(repo, inputs, roots, counter, trace, *, bindings_only=False):
    first, second, revise = trace['model_calls']
    if (trace['status'] != 'ok' or trace['usage_source'] != 'provider'
            or trace['tokenizer_sha256'] != TOKENIZER_SHA256
            or [s['stage'] for s in (first, second, revise)] != ['select_1', 'select_2', 'revise']):
        raise ValueError('expected completed provider trace')
    stop = json.loads(second['response']['choices'][0]['message']['content'])
    if stop != {'operations': [], 'done': True} or stop['done'] is not True:
        raise ValueError('second selection was not an empty stop')
    requests = [s['request'] for s in (first, second, revise)]
    baseline = measure(repo, inputs, roots, counter, [first['response'], second['response']], requests)
    if baseline['estimated_serialized_tokens'] != revise['estimated_serialized_tokens']:
        raise ValueError('archived tokenizer measurement mismatch')
    tool, = baseline['tools']
    row, = tool['results']
    if (tool['operation']['tool'] != 'read' or tool['operation']['revision'] != 'head'
            or row['start_line'] != 1 or row['end_line'] != row['line_count']
            or not row['path'].endswith('.py')):
        raise ValueError('expected one complete HEAD Python read')
    target, plans = searches(row, roots)
    runner = run_review
    if bindings_only:
        from adapter import repo_review_bindings
        runner = repo_review_bindings.run_review
        plans = [('bindings', directory, query) for name, directory, query in plans if name == 'references']
    arms = {'stop': baseline}
    for name, directory, query in plans:
        op = dict(tool='search', revision='head', directory=directory, query=query)
        synthetic = mock_reply(dict(operations=[op], done=True))
        arms[name] = measure(repo, inputs, roots, counter, [first['response'], synthetic], requests[:2], runner=runner)
    preserved = None
    if 'package' in arms:
        full = arms['references']['tools'][-1]['results']
        narrow = arms['package']['tools'][-1]['results']
        preserved = bool(narrow) and narrow == [hit for hit in full if hit['path'] != row['path']]
    return dict(mode='offline revision inputs only', pr=inputs['pr'], target=target,
                historical_revise_prompt_tokens=revise['usage']['prompt_tokens'],
                package_preserves_external_hits=preserved, tokenizer_sha256=TOKENIZER_SHA256, arms=arms)


def replay(source, *, bindings_only=False):
    hashes = json.loads((source / 'original-live-sha256.json').read_bytes())
    verified = {}

    def load(name):
        data = (source / name).read_bytes()
        verified[name] = hashlib.sha256(data).hexdigest()
        if verified[name] != hashes[name]:
            raise ValueError(f'archive hash mismatch: {name}')
        return json.loads(data)

    result = compare(source / 'repo', load('c/input/findings.json'), load('config.json')['roots'],
                     TokenCounter(ROOT / 'configs/tokenizer-v41/tokenizer.json'),
                     load('c/reviewer/result/trace.json'), bindings_only=bindings_only)
    return dict(result, input_sha256=verified)
