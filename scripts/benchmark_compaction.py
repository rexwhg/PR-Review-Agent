"""Offline paired revision requests, scored against fixed Git objects."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path
import tempfile

from adapter import repo_review, repo_review_compact
from adapter.repo_context import RepoContext


ROOT = Path(__file__).resolve().parents[1]
TEST = "src/test_api.py"
CLIENT = "src/client.py"
TARGET = 2400
PATHS = [f"src/library/m{i}.py" for i in range(5)]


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


def mock_reply(payload):
    return dict(choices=[dict(finish_reason='stop', message=dict(content=repo_review.compact(payload)))],
                usage=dict(prompt_tokens=0, completion_tokens=0))


def fixture(repo):
    files = {TEST: "from library.m0 import apply\napply(42)\n"}
    operations = []
    for i, path in enumerate(PATHS):
        files[path] = (
            f"def apply(value: int) -> int:\n    return value + {i}\n"
            + "".join(
                f"# repeated diagnostic {i} sample {n} unused\n" for n in range(90)
            )
        )
        operations.append(
            dict(tool="read", revision="head", path=path, start_line=1, end_line=92)
        )
    inputs = checkout(repo, files)
    inputs["findings"] = [
        dict(file=p, start_line=2, end_line=2, message="Check return value")
        for p in PATHS
    ]
    return inputs, operations


def execute(repo, inputs, operations, counter, **kwargs):
    replies = [
        mock_reply(dict(operations=operations[:2], done=False)),
        mock_reply(dict(operations=operations[2:], done=True)),
        mock_reply(dict(findings=[])),
    ]
    model = repo_review.MockModel(replies)
    runner = repo_review_compact.run_review if kwargs else repo_review.run_review
    result = runner(repo, inputs, ["src"], counter, model, **kwargs)
    if result["trace"]["status"] == "fallback" and result["findings"] != inputs:
        raise ValueError("fallback changed candidates")
    return result["trace"], model.requests


def score(context, rows, expected):
    retained = set()
    visible = wrong = indexed = 0
    for row in rows:
        # The evaluator reads fixed Git objects, outside the Reviewer's tool budget.
        commit = row["commit"]
        if commit not in context.commits.values():
            raise ValueError("unrelated revision")
        first, last = row["start_line"], row["end_line"]
        (source,) = context._read(commit, row["path"], first, last)
        if "text" not in row:
            if row != {k: v for k, v in source.items() if k != "text"}:
                raise ValueError("stale evidence index")
            indexed += 1
            continue
        lines = row["text"].split("\n")
        original = source["text"].split("\n")
        if len(lines) != last - first + 1:
            raise ValueError("line count drift")
        for offset, text in enumerate(lines):
            visible += 1
            key = (commit, row["path"], first + offset)
            if (
                any(row[k] != source[k] for k in ("commit", "blob", "line_count"))
                or text != original[offset]
            ):
                wrong += 1
            elif key in expected:
                retained.add(key)
    return dict(
        retained=len(retained),
        expected=len(expected),
        wrong=wrong,
        visible=visible,
        indexes=indexed,
    )


def benchmark(*, inject_regression=False):
    counter = repo_review.TokenCounter(ROOT / "configs/tokenizer-v41/tokenizer.json")
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        inputs, ops = fixture(repo)
        pr = inputs["pr"]
        baseline, requests = execute(repo, inputs, ops, counter)
        if baseline["status"] != "ok" or len(requests) != 3:
            raise ValueError(baseline["reason"])
        result = dict(
            head=pr["head"],
            target=TARGET,
            operations=len(ops),
            raw_prompt=counter.count(repo_review.compact(requests[-1])),
            raw_context=baseline["context_tokens"],
        )
        expected = {(pr["head"], path, n) for path in PATHS for n in (1, 2)}
        for strategy in ("truncate", "window", "evidence"):
            trace, delivered = execute(
                repo, inputs, ops, counter, strategy=strategy, target_tokens=TARGET
            )
            if trace["status"] != "ok" or len(delivered) != 3:
                raise ValueError(trace["reason"])
            messages = delivered[-1]["messages"]
            original = requests[-1]["messages"]
            if (
                delivered[:2] != requests[:2]
                or trace["tools"] != baseline["tools"]
                or messages[:3] != original[:3]
                or messages[4] != original[4]
                or messages[-1] != original[-1]
                or trace["model_calls"][-1]["request"] != delivered[-1]
            ):
                raise ValueError("paired inputs or request trace changed")
            rows = json.loads(messages[-2]["content"].rsplit("\n", 1)[1])
            context = RepoContext(repo, pr["base"], pr["head"], ["src"])
            if inject_regression and strategy == "evidence":
                # Corrupt the delivered source before independent Git verification.
                rows[0]["text"] += " shifted"
            metrics = score(context, rows, expected)
            payload = repo_review.compact(delivered[-1])
            result[strategy] = dict(
                **metrics,
                prompt=counter.count(payload),
                context=counter.count(repo_review.compact(rows)),
                sha256=hashlib.sha256(payload.encode()).hexdigest(),
            )
        trace, delivered = execute(
            repo, inputs, ops, counter, strategy="evidence", target_tokens=1
        )
        result["rejected"] = (
            trace["status"] == "fallback"
            and "rejected" in trace["compaction"]
            and delivered == requests[:2]
        )
        return result


def check(result):
    for name in ("truncate", "window", "evidence"):
        row = result[name]
        if (
            row["expected"] != 10
            or row["wrong"]
            or not row["visible"]
            or row["context"] > TARGET
            or row["prompt"] > 24000
        ):
            raise ValueError("invalid revision metrics: " + name)
    row = result["evidence"]
    if not (
        row["retained"] == 10
        and row["indexes"] == 5
        and result["rejected"]
        and result["operations"] == 5
        and TARGET < result["raw_context"] <= 6000
        and row["prompt"] < result["raw_prompt"]
    ):
        raise ValueError("evidence retention, budget or rejection regression")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = benchmark()
    check(result)
    with args.output.open("x") as output:
        json.dump(result, output, indent=2)
    print(json.dumps(result, indent=2))
