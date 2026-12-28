"""Opt-in revision packing. Selection and the original Git ledger stay unchanged."""

import json

from adapter import repo_review as review
from adapter.context_compaction import pack, validate_options


def reread(context, index):
    """Read through a budgeted RepoContext, never accept a replacement revision."""
    revision = next(
        (key for key, value in context.commits.items() if value == index["commit"]),
        None,
    )
    operation = {k: index[k] for k in ("path", "start_line", "end_line")}
    (row,) = context.execute(dict(operation, tool="read", revision=revision))
    if {k: v for k, v in row.items() if k != "text"} != index:
        raise ValueError("stale evidence index")
    return row


def prepare(messages, counter, strategy, target):
    # The runner uses compact JSON, so a literal newline always belongs to the envelope.
    initial = json.loads(messages[1]["content"].rsplit("\n", 1)[1])
    rows = []
    envelopes = []
    for message in messages[3:-1:2]:
        header, data = message["content"].split("\n", 1)
        body, sep, empty = data.partition("\n")
        rows.extend(json.loads(body))
        envelopes.append((message, header + "\n", sep + empty))
    pins = set()
    for row in rows:
        first, last = row["start_line"], row["end_line"]
        key = row["commit"], row["blob"], row["path"]
        # Every search hit and every precise one-line read is evidence.
        if first == last:
            pins.add((*key, first))
        if row["commit"] == initial["pr"]["head"]:
            for candidate in initial["candidate_findings"]:
                if row["path"] == candidate["file"]:
                    lo, hi = (
                        max(first, candidate["start_line"]),
                        min(last, candidate["end_line"]),
                    )
                    pins.update((*key, line) for line in range(lo, hi + 1))
    packed = pack(rows, pins, counter, target, strategy)
    if not any(row.get("text", "").strip() for row in packed):
        raise ValueError("no visible source fits revision budget")
    if packed != rows:
        for message, prefix, suffix in envelopes:
            message["content"] = prefix + "[]" + suffix
        message, prefix, suffix = envelopes[-1]
        message["content"] = (
            prefix + "Consolidated results for all rounds. Entries without text "
            "are indexes only, not source evidence.\n" + review.compact(packed) + suffix
        )
    return dict(
        strategy=strategy,
        target=target,
        pins=len(pins),
        before=counter.count(review.compact(rows)),
        after=counter.count(review.compact(packed)),
    )


def run_review(
    repo, findings, roots, counter, model, *, strategy="evidence", target_tokens=4500
):
    """Same injected model interface as repo_review. Never initiate a retry."""
    validate_options(target_tokens, strategy)
    metrics = {}

    class RevisionModel:
        source = model.source

        def complete(self, request):
            messages = request["messages"]
            if len(messages) in (5, 7):
                metrics["original_prompt"] = counter.count(review.compact(request))
                try:
                    if not messages[-1]["content"].startswith("Revise the candidates"):
                        raise ValueError("unknown revision envelope")
                    metrics.update(prepare(messages, counter, strategy, target_tokens))
                    metrics["prompt"] = counter.count(review.compact(request))
                    if metrics["prompt"] > review.MAX_PROMPT_TOKENS:
                        raise ValueError("packed prompt exceeds limit")
                except (KeyError, TypeError, ValueError) as exc:
                    metrics["rejected"] = str(exc)
                    raise
            return model.complete(request)

    result = review.run_review(repo, findings, roots, counter, RevisionModel())
    trace = result["trace"]
    trace["compaction"] = metrics
    if metrics:
        # The runner keeps the same request object in its event. Report actual delivery.
        event = trace["model_calls"][-1]
        event["estimated_serialized_tokens"] = counter.count(
            review.compact(event["request"])
        )
        if "rejected" in metrics:
            event["status"] = "packing_rejected"
            trace["reason"] = metrics["rejected"]
            trace["usage_summary"]["calls_without_usage"] -= 1
    return result
