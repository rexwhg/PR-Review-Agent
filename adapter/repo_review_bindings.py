"""Opt-in Python patch search for the second selection of repo_review."""
import ast
from importlib.util import resolve_name
from pathlib import PurePosixPath
import types

from adapter import repo_context as limits
from adapter import repo_review as original
from adapter.repo_context import ContextError, RepoContext


def _qualified(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return [node.id, *reversed(parts)]
    return []


def _bindings(tree, package):
    """Keep unique module bindings. Even a possible shadow suppresses that name."""
    found = {}

    def bind(name, node=None, target=None):
        found[name] = (node, target) if node and name not in found else None

    top = set(tree.body)
    # A single top-level `name = value` keeps its statement so getattr can fold a constant attribute name.
    simple = {node.targets[0]: node for node in tree.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = ""
            if isinstance(node, ast.ImportFrom):
                try:
                    module = resolve_name("." * node.level + (node.module or ""), package)
                except ImportError:
                    module = None
                prefix = module + "." if module else None
            for alias in node.names:
                if alias.name == "*":
                    return {}
                name = alias.asname or alias.name
                if isinstance(node, ast.Import) and not alias.asname:
                    name = name.split(".")[0]
                target = prefix + (alias.name if alias.asname else name) if prefix is not None else None
                bind(name, node if node in top and target else None, target)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bind(node.name, node if node in top and not isinstance(node, ast.ClassDef) else None)
        elif isinstance(node, ast.arg):
            bind(node.arg)
        elif isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            parts = _qualified(node)
            if parts:
                bind(parts[0], simple.get(node))
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            bind(node.name)
        elif isinstance(node, ast.MatchMapping):
            bind(node.rest)
    return found


def _string(node):
    """Fold string literals joined by +. Iterative so deep chains cannot exhaust the stack."""
    parts, stack = [], [node]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            stack += [node.right, node.left]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            parts.append(node.value)
        else:
            return None
    return "".join(parts)


def _calls(tree, bindings):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        parts = _qualified(node.func)
        fn = node.func
        if (isinstance(fn, ast.Call) and isinstance(fn.func, ast.Name) and fn.func.id == "getattr"
                and "getattr" not in bindings and len(fn.args) == 2 and not fn.keywords):
            attr = fn.args[1]
            if isinstance(attr, ast.Name) and bindings.get(attr.id):
                statement = bindings[attr.id][0]
                # Only a unique module constant assigned before the call names the attribute.
                attr = statement.value if isinstance(statement, ast.Assign) and statement.lineno < node.lineno else None
            attr = _string(attr) if attr else None
            receiver = _qualified(fn.args[0])
            if receiver and attr and attr.isidentifier():
                parts = [*receiver, attr]
        if parts and bindings.get(parts[0]):
            statement, prefix = bindings[parts[0]]
            if prefix and statement.lineno < node.lineno:
                yield ".".join([prefix, *parts[1:]]), statement, node


def _parse(text):
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _target(text, query):
    """None preserves literal searches. Empty string means an unresolved patch."""
    tree = _parse(text)
    if not tree:
        return None
    patches = {node.args[0].value for node in ast.walk(tree)
               if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and node.func.attr == "patch" and node.args and isinstance(node.args[0], ast.Constant)
               and isinstance(node.args[0].value, str)}
    candidates = {patch for patch in patches if patch.endswith("." + query)}
    if not candidates:
        return None
    targets = candidates.intersection(name for name, _, _ in _calls(tree, _bindings(tree, "")))
    return targets.pop() if len(targets) == 1 else ""


class BindingContext(RepoContext):
    def _search(self, commit, directory, query):
        directory = self._path(directory)
        if not isinstance(query, str) or not query.isidentifier() or len(query.encode()) > 256:
            return super()._search(commit, directory, query)
        first = self.trace[0]
        if (len(self.trace) != 2 or first.get("status") != "ok"
                or first["operation"]["tool"] != "read" or first["operation"]["revision"] != "head"
                or self.trace[-1]["operation"]["revision"] != "head" or directory not in self.roots):
            return super()._search(commit, directory, query)
        row, = first["results"]
        path = PurePosixPath(row["path"])
        if (path.suffix != ".py" or not path.is_relative_to(directory)
                or row["start_line"] != 1 or row["end_line"] != row["line_count"]):
            return super()._search(commit, directory, query)
        target = _target(row["text"], query)
        if target is None:
            return super()._search(commit, directory, query)
        if not target:
            return []
        entries = self._entries(commit, directory, recursive=True)
        if len(entries) > limits.MAX_FILES:
            raise ContextError("search file limit exceeded")
        root = next((p for p in path.parents if p.name == "src" and p.is_relative_to(directory)),
                    PurePosixPath(directory))
        modules, ambiguous = self._modules(entries, root, directory)
        return self._evidence(commit, target, modules, ambiguous, row["path"])

    def _modules(self, entries, root, directory):
        modules, ambiguous = {}, set()
        for entry in entries:
            file = PurePosixPath(entry[3])
            if entry[0] not in ("100644", "100755") or file.suffix != ".py":
                continue
            try:
                self._path(entry[3])
            except ContextError:
                continue
            relative = file.relative_to(root if file.is_relative_to(root) else directory)
            parts = relative.with_suffix("").parts
            if not all(part.isidentifier() for part in parts):
                continue
            name = ".".join(parts[:-1] if file.name == "__init__.py" else parts)
            if name in modules:
                ambiguous.add(name)
            modules[name] = entry
        return modules, ambiguous

    def _evidence(self, commit, target, modules, ambiguous, source):
        selected = {}

        def add(entry, lines, node):
            end = node.end_lineno if isinstance(node, (ast.Import, ast.ImportFrom)) else node.lineno
            for n in range(node.lineno, end + 1):
                selected[entry[3], n] = dict(commit=commit, blob=entry[2], path=entry[3],
                    line_count=len(lines), start_line=n, end_line=n, text=lines[n - 1])
                if len(selected) > limits.MAX_SEARCH_LINES:
                    raise ContextError("search result line limit exceeded")

        current = target
        visited = set()
        while current not in visited:
            visited.add(current)
            module, _, symbol = current.rpartition(".")
            if module in ambiguous or module not in modules:
                return []
            entry = modules[module]
            lines = self._text(entry)
            tree = _parse("\n".join(lines))
            package = module if entry[3].endswith("/__init__.py") else module.rpartition(".")[0]
            binding = _bindings(tree, package).get(symbol) if tree else None
            if not binding or isinstance(binding[0], ast.Assign):
                return []
            node, current = binding
            add(entry, lines, node)
            if current is None:
                break
        else:
            return []

        for module, entry in modules.items():
            if module in ambiguous or entry[3] == source:
                continue
            try:
                lines = self._text(entry)
            except ContextError as exc:
                if str(exc) in ("binary file denied", "non-text file denied"):
                    continue
                raise
            tree = _parse("\n".join(lines))
            if tree:
                package = module if entry[3].endswith("/__init__.py") else module.rpartition(".")[0]
                for name, statement, call in _calls(tree, _bindings(tree, package)):
                    # A re-export's local calls resolve to the defining module, not the patched path.
                    local_call = isinstance(call.func, ast.Name) and f"{module}.{call.func.id}" == target
                    if name == target or local_call:
                        add(entry, lines, statement)
                        add(entry, lines, call)
        return list(selected.values())


# Match the existing reviewer variants without mutating the frozen runner or process globals.
_run = types.FunctionType(original.run_review.__code__, dict(vars(original), RepoContext=BindingContext))


def run_review(repo, findings, roots, counter, model):
    result = _run(repo, findings, roots, counter, model)
    result["trace"]["retrieval_policy"] = "python-patch-bindings-v1"
    return result


main = types.FunctionType(original.main.__code__, dict(vars(original), run_review=run_review))
if __name__ == "__main__":
    main()
