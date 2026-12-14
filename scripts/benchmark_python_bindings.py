"""Offline second-selection comparison. Labels never enter the reviewer checkout."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from adapter import repo_review
from scripts.replay_stopped_selection import ROOT, mock_reply, searches

TEST = "src/test_api.py"
API = "src/library/api.py"
HANDLER = "src/library/handler.py"
CLIENT = "src/client.py"
SOURCE = "import library.api as api\nmock.patch('library.api.submit')\napi.submit(1, 2)\n"
DEFAULT = {TEST: SOURCE, API: "from library.handler import submit\n", HANDLER: "def submit(x): pass\n"}


def cases():
    # Each expected line is an import along the binding chain, a definition or a bound call.
    chain = [(API, 1), (HANDLER, 1)]
    yield "same_name", {"src/library/other.py": "def submit(a, b): pass\n"}, chain
    yield "direct", {API: "def submit(a, b): pass\n"}, [(API, 1)]
    yield "relative", {API: "from .handler import submit\n"}, chain
    yield "alias", {API: "from .handler import send as submit\n", HANDLER: "async def send(x): pass\n"}, chain
    bridge = "src/library/bridge.py"
    yield "two_hops", {API: "from .bridge import transfer as submit\n",
                       bridge: "from library.handler import submit as transfer\n"}, chain + [(bridge, 1)]
    for name, text in {
        "outside": "from library import api\napi.submit(3)\n",
        "external_alias": "from library.api import submit as send\nsend(3)\n",
        "module_alias": "import library.api as service\nservice.submit(3)\n",
        "inside_function": "from library.api import submit\ndef run(): return submit(3)\n",
        "qualified": "import library.api\nlibrary.api.submit(3)\n",
    }.items():
        yield name, {CLIENT: text}, chain + [(CLIENT, 1), (CLIENT, 2)]
    for name, text in {
        "parameter_shadow": "from library import api\ndef run(api): return api.submit(2)\n",
        "caller_rebound": "from library import api\napi = other\napi.submit(3)\n",
        "unrelated": "from thirdparty.api import submit\nsubmit(3)\n",
        "comment": "# api.submit()\ntext = 'submit'\n",
    }.items():
        yield name, {CLIENT: text}, chain
    for name, change in {
        "rebind": {TEST: SOURCE.replace("api.submit(1", "api = object(); api.submit(1")},
        "shadow": {TEST: SOURCE.replace("api.submit(1", "def test_it(api): api.submit(1")},
        "mutation": {TEST: SOURCE.replace("api.submit(1", "api.submit = fake; api.submit(1")},
        "conditional": {API: "if debug:\n    from library.handler import submit\n"},
        "cycle": {HANDLER: "from library.api import submit\n"},
        "bad_module": {HANDLER: "def submit(:\n"},
        "overwritten": {API: "from library.handler import submit\nsubmit = fake\n"},
        "missing_module": {API: "from unknown import submit\n"},
    }.items():
        yield name, change, []
    # Keep the original dynamic-call miss and its counterexamples in the denominator.
    yield "dynamic", {CLIENT: "from library import api\ngetattr(api, 'submit')(3)\n"}, chain + [(CLIENT, 1), (CLIENT, 2)]

    for name, text in {
        "fake_getattr": "from library import api\ngetattr = fake\ngetattr(api, 'submit')(3)\n",
        "shadowed_getattr": "from library import api\ndef run(getattr): return getattr(api, 'submit')(3)\n",
        "different_attr": "from library import api\ngetattr(api, 'submit_all')(3)\n",
        "reference_only": "from library import api\nhandler = getattr(api, 'submit')\n",
        "other_module": "from other import api\ngetattr(api, 'submit')(3)\n",
    }.items():
        yield name, {CLIENT: text}, chain
    yield "getattr_alias", {CLIENT: "import library.api as service\ngetattr(service, 'submit')(3)\n"}, chain + [(CLIENT, 1), (CLIENT, 2)]
    yield "computed", {CLIENT: "from library import api\nname = 'sub' + 'mit'\ngetattr(api, name)(3)\n"}, chain + [(CLIENT, 1), (CLIENT, 3)]
    for name, text in {
        "computed_rebound": "from library import api\nname = 'submit'\nname = 'other'\ngetattr(api, name)(3)\n",
        "computed_late": "from library import api\ndef run(): return getattr(api, name)(3)\nname = 'submit'\n",
        "computed_other_attr": "from library import api\nname = 'submit' + '_all'\ngetattr(api, name)(3)\n",
    }.items():
        yield name, {CLIENT: text}, chain


def checkout(repo, files):
    env = dict({k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z")

    def git(*args):
        return subprocess.check_output(["git", "-C", repo, "-c", "core.hooksPath=/dev/null",
                                        "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                                        *args], env=env, text=True).strip()

    git("init", "-q", "--object-format=sha1")
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    git("add", "src/library")
    if CLIENT in files:
        git("add", CLIENT)
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("add", TEST)
    git("commit", "-qm", "head")
    return dict(pr=dict(repo="https://github.com/example/synthetic", pr_number=1,
                        base=base, head=git("rev-parse", "HEAD")), agent="fixture", findings=[])


def run_case(repo, inputs, source, counter, arm, runner):
    _, plans = searches(dict(path=TEST, text=source), ["src"])
    _, directory, query = next(p for p in plans if p[0] == ("package" if arm == "package" else "references"))
    read = dict(tool="read", revision="head", path=TEST, start_line=1, end_line=len(source.splitlines()))
    search = dict(tool="search", revision="head", directory=directory, query=query)
    model = repo_review.MockModel([mock_reply(dict(operations=[read], done=False)),
                                  mock_reply(dict(operations=[search], done=True)), mock_reply(dict(findings=[]))])
    result = runner(repo, inputs, ["src"], counter, model)
    trace = result["trace"]
    rows = trace["tools"][-1].get("results", [])
    if trace["status"] == "ok":
        assert len(model.requests) == 3 and repo_review.compact(rows) in model.requests[-1]["messages"][-2]["content"]
    else:
        assert result["findings"] == inputs
        rows = []
    return dict(status=trace["status"], reason=trace["reason"], operations=len(trace["tools"]),
                tokens=trace["context_tokens"], result_bytes=sum(t.get("result_bytes", 0) for t in trace["tools"]),
                requests=[hashlib.sha256(repo_review.compact(x).encode()).hexdigest() for x in model.requests],
                evidence=[[r["path"], r["start_line"], r["blob"]] for r in rows if r["path"] != TEST])


def benchmark(runners):
    counter = repo_review.TokenCounter(ROOT / "configs/tokenizer-v41/tokenizer.json")
    rows = []
    (ROOT / "runs").mkdir(exist_ok=True)
    for name, delta, expected in cases():
        for noise in (0, 8, 64, 128):
            files = {**DEFAULT, **delta}
            for i in range(0, noise, 8):
                files[f"src/library/noise_{i}.py"] = "".join(
                    f"class Service{j}:\n    def submit(self, arg): pass\n" for j in range(i, i + 8))
            with tempfile.TemporaryDirectory(dir=ROOT / "runs") as tmp:
                repo = Path(tmp)
                inputs = checkout(repo, files)
                arms = {}
                for arm, runner in runners.items():
                    result = run_case(repo, inputs, files[TEST], counter, arm, runner)
                    selected = {(p, n) for p, n, _ in result["evidence"]}
                    arms[arm] = dict(result, hits=len(selected.intersection(expected)),
                                     extras=len(selected.difference(expected)))
                if any(result["requests"][:2] != arms["references"]["requests"][:2] for result in arms.values()):
                    raise ValueError(f"selection request changed: {name}/{noise}")
                rows.append(dict(case=name, noise=noise, pr=inputs["pr"], expected=expected, arms=arms))
    return rows


def summarize(rows, arm):
    results = [row["arms"][arm] for row in rows]
    positive = [(row, result) for row, result in zip(rows, results) if row["expected"]]
    negative = [result for row, result in zip(rows, results) if not row["expected"]]
    return dict(cases=len(rows), hits=sum(r["hits"] for r in results),
                expected=sum(len(r["expected"]) for r in rows), extras=sum(r["extras"] for r in results),
                exact_positive=sum(r["hits"] == len(row["expected"]) and not r["extras"] for row, r in positive),
                positives=len(positive), clean_negative=sum(r["status"] == "ok" and not r["extras"] for r in negative),
                negatives=len(negative), failures=Counter(r["reason"] for r in results if r["status"] != "ok"),
                max_operations=max(r["operations"] for r in results), max_context_tokens=max(r["tokens"] for r in results),
                max_result_bytes=max(r["result_bytes"] for r in results),
                lost_vs_references=[(row["case"], row["noise"]) for row, result in zip(rows, results)
                                    if result["hits"] < row["arms"]["references"]["hits"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", action="store_true")
    mode.add_argument("--verify-baseline", type=Path)
    args = parser.parse_args()
    runners = {"references": repo_review.run_review, "package": repo_review.run_review}
    if not args.baseline:
        from adapter import repo_review_bindings
        runners["bindings"] = repo_review_bindings.run_review
    if args.output.exists():
        parser.error("output already exists")
    rows = benchmark(runners)
    with args.output.open("x") as out:
        json.dump(rows, out, indent=2)
    rows = json.loads(args.output.read_bytes())
    if args.verify_baseline:
        baseline = [{**row, "arms": {k: v for k, v in row["arms"].items() if k != "bindings"}} for row in rows]
        if baseline != json.loads(args.verify_baseline.read_bytes()):
            raise ValueError("baseline mismatch")
    groups = {"all": rows, **{str(n): [row for row in rows if row["noise"] == n] for n in (0, 8, 64, 128)}}
    print(json.dumps({key: {arm: summarize(group, arm) for arm in runners} for key, group in groups.items()}, indent=2))
