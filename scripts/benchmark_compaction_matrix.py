"""Paired synthetic revisions. Targets never enter the reviewer checkout."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import median
import tempfile

from adapter import repo_review as review
from adapter.repo_context import RepoContext
from scripts.benchmark_compaction import ROOT, TEST, checkout, execute, score

STRATEGIES = ("truncate", "window", "evidence")
CASES = ("distinct", "dense", "mixed", "fstring", "bytes", "tokens")
LIMITS = {
    "bytes": "context byte limit exceeded",
    "tokens": "context token limit exceeded",
}


def targets(case):
    return (2400,) if case in LIMITS else (1, 1100, 2400, 6000)


def source(case, i, suffix):
    key = f"item{i}"
    lines = [f"def {key}(x):", f"    return x + {i}"]
    pin, wanted = 2, [1, 2]
    if case == "dense":
        lines = [
            line
            for j in range(28)
            for line in (f"def {key}_{j}(x):", f"    return x + {j}")
        ]
        wanted = [*range(1, 57, 2), 2]
    elif case in LIMITS:
        if i == 3:
            lines.append("# " + ("a" * 25000 if case == "bytes" else " 7" * 7000))
    else:
        if case == "fstring":
            lines = [
                'DOC = f"""value {42}',
                "def fake(x",
                "class Ghost(",
                '"""',
                f"def {key}(",
                "    x,",
                "):",
                f"    return x + {i}",
            ]
            pin, wanted = 3, [3, 5, 6, 7]
        elif suffix != "py":
            lines = {
                "js": [f"function {key}(x) {{", f"  return x + {i}", "}"],
                "go": [
                    "package example",
                    f"func {key}(x int) int {{",
                    f"  return x + {i}",
                    "}",
                ],
                "rs": [f"fn {key}(x: i32) -> i32 {{", f"  x + {i}", "}"],
            }[suffix]
            if suffix == "go":
                pin, wanted = 3, [2, 3]
        for n in range(50 if case == "fstring" else 25):
            digest = hashlib.sha256(f"{key}/{n}".encode()).hexdigest()[:32]
            lines.append(f'K{n} = "{digest}"' if suffix == "py" else f"// {digest}")
    return lines, pin, wanted


def fixture(repo, case):
    files = {TEST: "# synthetic change\n"}
    ops, candidates, expected = [], [], set()
    for i, suffix in enumerate(
        ("py", "js", "go", "rs")
        if case == "mixed"
        else ("py",) * (2 if case == "fstring" else 4)
    ):
        path = f"src/library/item{i}.{suffix}"
        lines, pin, wanted = source(case, i, suffix)
        files[path] = "\n".join(lines) + "\n"
        for start, end in (
            [(1, 29), (30, len(lines))] if case == "fstring" else [(1, len(lines))]
        ):
            ops.append(
                dict(
                    tool="read",
                    revision="head",
                    path=path,
                    start_line=start,
                    end_line=end,
                )
            )
        candidates.append(
            dict(file=path, start_line=pin, end_line=pin, message="Check this line")
        )
        expected.update((path, n) for n in wanted)
    inputs = checkout(repo, files)
    inputs["findings"] = candidates
    return inputs, ops, {(inputs["pr"]["head"], p, n) for p, n in expected}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def records(request):
    # An unchanged request still has two populated result envelopes.
    rows = []
    for msg in request["messages"][3:-1:2]:
        body = msg["content"].partition("\nSearches with zero matches (not errors): ")[
            0
        ]
        rows.extend(json.loads(body.rsplit("\n", 1)[1]))
    return rows


def positions(rows):
    return Counter(
        (row["commit"], row["path"], n)
        for row in rows
        for n in range(row["start_line"], row["end_line"] + 1)
    )


def check_layout(rows, original, strategy, pins):
    # Matrix reads are disjoint. Every visible line or index must come from them.
    if strategy == "evidence":
        require(positions(rows) == positions(original), "missing or extra source range")
        visible = positions(r for r in rows if "text" in r)
        require(pins <= visible.keys(), "missing protected line")
    else:
        subset = (
            original[: len(rows)] if strategy == "truncate" else original[-len(rows) :]
        )
        require(rows and rows == subset, "not a whole-record prefix or suffix")


def check_trace(trace, requests, counter, ops):
    tools = trace["tools"]
    require([t["operation"] for t in tools] == ops and len(ops) == 4, "operation drift")
    require(trace["tokenizer_sha256"] == review.TOKENIZER_SHA256, "tokenizer drift")
    require(
        2 + sum(t.get("result_bytes", 0) for t in tools) <= 24000
        and sum(
            counter.count(review.compact(t["results"])) for t in tools if "results" in t
        )
        <= 6000,
        "tool budget exceeded",
    )
    require(len(trace["model_calls"]) >= len(requests), "missing events")
    for request, event in zip(requests, trace["model_calls"]):
        require(
            request == event["request"]
            and request["max_tokens"] == 2048
            and counter.count(review.compact(request))
            == event["estimated_serialized_tokens"]
            <= 24000,
            "request drift or budget exceeded",
        )


def measure(args, context, expected, baseline, original, strategy, target):
    _, inputs, ops, counter = args
    trace, requests = execute(*args, strategy=strategy, target_tokens=target)
    check_trace(trace, requests, counter, ops)
    require(
        requests[:2] == original[:2] and trace["tools"] == baseline["tools"],
        "unpaired selection",
    )
    if trace["status"] == "fallback":
        reason = trace["reason"]
        if baseline["status"] == "ok":
            require(
                trace["model_calls"][-1]["status"] == "packing_rejected"
                and reason
                in (
                    "protected lines and index exceed budget",
                    "empty context exceeds budget",
                    "no visible source fits revision budget",
                ),
                "unexpected packing failure",
            )
        else:
            require(reason == baseline["reason"], "wrong raw failure")
        require(len(requests) == 2, "revision delivered on rejection")
        return dict(
            rejected=reason,
            retained=0,
            visible=0,
            wrong=0,
            indexes=0,
            reread=0,
            delta=None,
        )
    require(len(requests) == len(original) == 3, "missing revision")
    request = requests[-1]
    messages = request["messages"]
    raw = original[-1]["messages"]
    require(
        len(messages) == len(raw) == 7
        and all(messages[n] == raw[n] for n in (0, 1, 2, 4, 6)),
        "revision envelope drift",
    )
    rows = records(request)
    pins = {
        (inputs["pr"]["head"], c["file"], c["start_line"]) for c in inputs["findings"]
    }
    # Check the exact Python targets, including the unpinned declaration in mixed.
    pins.update(key for key in expected if key[1].endswith(".py"))
    check_layout(rows, records(original[-1]), strategy, pins)
    packed = review.compact(rows)
    require(
        counter.count(packed) <= target and len(packed.encode()) <= 24000,
        "packing limit",
    )
    if target == 6000:
        require(request == original[-1], "unnecessary rewrite")
    metrics = score(context, rows, expected)
    # score only increments its index count after a successful Git read.
    reread = metrics.pop("indexes")
    payload = review.compact(request)
    prompt = counter.count(payload)
    return dict(
        **metrics,
        rejected=None,
        reread=reread,
        indexes=sum("text" not in row for row in rows),
        prompt=prompt,
        delta=prompt - counter.count(review.compact(original[-1])),
        context=counter.count(packed),
        sha256=hashlib.sha256(payload.encode()).hexdigest(),
    )


def run_case(repo, case, counter):
    inputs, ops, expected = fixture(repo, case)
    args = repo, inputs, ops, counter
    pr = inputs["pr"]
    context = RepoContext(repo, pr["base"], pr["head"], ["src"])
    baseline, original = execute(*args)
    check_trace(baseline, original, counter, ops)
    prompt = None
    if case in LIMITS:
        require(
            baseline["status"] == "fallback"
            and baseline["reason"] == LIMITS[case]
            and len(original) == 2
            and baseline["tools"][-1]["status"] == "rejected",
            "raw limit missed",
        )
    else:
        require(baseline["status"] == "ok" and len(original) == 3, "invalid baseline")
        raw = score(context, records(original[-1]), expected)
        require(
            raw["wrong"] == 0 and raw["retained"] == len(expected),
            "incomplete raw evidence",
        )
        prompt = counter.count(review.compact(original[-1]))
    for target in targets(case):
        arms = {
            s: measure(args, context, expected, baseline, original, s, target)
            for s in STRATEGIES
        }
        yield dict(
            case=case,
            head=pr["head"],
            target=target,
            operations=len(ops),
            expected=len(expected),
            raw_prompt=prompt,
            raw_reason=baseline["reason"],
            arms=arms,
        )


def distribution(values):
    return (
        dict(
            n=len(values),
            minimum=min(values),
            median=median(values),
            maximum=max(values),
        )
        if values
        else dict(n=0)
    )


def summarize(rows, strategy):
    arms = [r["arms"][strategy] for r in rows]
    sent = [r for r in rows if not r["arms"][strategy]["rejected"]]
    common = [r for r in sent if all(not a["rejected"] for a in r["arms"].values())]
    return dict(
        groups=len(rows),
        rejected=len(rows) - len(sent),
        **{
            k: sum(a[k] for a in arms)
            for k in ("retained", "visible", "wrong", "indexes", "reread")
        },
        expected=sum(r["expected"] for r in rows),
        sent_expected=sum(r["expected"] for r in sent),
        common_retained=sum(r["arms"][strategy]["retained"] for r in common),
        common_expected=sum(r["expected"] for r in common),
        delta=distribution([r["arms"][strategy]["delta"] for r in sent]),
        common_delta=distribution([r["arms"][strategy]["delta"] for r in common]),
    )


def check(rows):
    require(
        len(rows) == 18
        and [(r["case"], r["target"]) for r in rows]
        == [(c, t) for c in CASES for t in targets(c)],
        "missing matrix cells",
    )
    for row in rows:
        case, target = row["case"], row["target"]
        expected = 116 if case == "dense" else 8
        require(row["expected"] == expected and row["operations"] == 4, "fixture drift")
        for s in STRATEGIES:
            arm = row["arms"][s]
            label = f"{case}/{target}/{s}"
            require(not arm["wrong"] and arm["indexes"] == arm["reread"], label)
            if (
                case in LIMITS
                or target == 1
                or (case == "dense" and s == "evidence" and target == 1100)
            ):
                require(
                    arm["rejected"]
                    and not arm["visible"]
                    and not arm["retained"]
                    and arm["delta"] is None,
                    label,
                )
                continue
            require(
                not arm["rejected"]
                and arm["visible"] > 0
                and arm["context"] <= target
                and arm["prompt"] <= 24000,
                label,
            )
            if target == 6000 or (case == "dense" and target == 2400):
                require(arm["retained"] == expected and arm["delta"] == 0, label)
            elif s == "evidence":
                require(
                    arm["retained"] >= (5 if case == "mixed" else expected)
                    and arm["delta"] < 0
                    and arm["indexes"] > 0,
                    label,
                )
                if case == "fstring":
                    require(arm["visible"] == expected, label)


def benchmark():
    counter = review.TokenCounter(ROOT / "configs/tokenizer-v41/tokenizer.json")
    rows = []
    for case in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            rows.extend(run_case(Path(tmp), case, counter))
    check(rows)
    return dict(
        tokenizer=review.TOKENIZER_SHA256,
        rows=rows,
        summary={s: summarize(rows, s) for s in STRATEGIES},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = benchmark()
    with args.output.open("x") as out:
        json.dump(result, out, indent=2)
    print(json.dumps(result["summary"], indent=2))
