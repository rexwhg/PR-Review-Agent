"""Pack trusted RepoContext read/search records into a token budget without calling a model."""

import itertools
import re
import tokenize

from adapter.repo_context import MAX_BYTES, MAX_READ_LINES
from adapter.repo_review import MAX_CONTEXT_TOKENS, compact

IDENTITY = ("commit", "blob", "path")
SIGNATURE = re.compile(r"\s*(?:async\s+def|def|class)\b")


def _string_lines(lines):
    """Exclude only string interiors observed within one contiguous excerpt."""
    inside = set()
    for first in lines:
        if first - 1 in lines:
            continue
        numbers = itertools.takewhile(lines.__contains__, itertools.count(first))
        source = (lines[n] + "\n" for n in numbers)
        try:
            for token in tokenize.generate_tokens(lambda: next(source, "")):
                if token.type == tokenize.STRING:
                    inside.update(range(first + token.start[0], first + token.end[0]))
        except (tokenize.TokenError, IndentationError):
            # A partial excerpt may start or stop inside another statement.
            continue
    return inside


def _signature(lines, start):
    """Return the line range from def/class to its closing colon; decorators and body excluded.

    A signature cut off by the available lines keeps its visible part. Matching is lexical, so
    signature-like lines inside a string are conservatively kept too.
    """
    numbers = list(itertools.takewhile(lines.__contains__, itertools.count(start)))
    source = (lines[number] + "\n" for number in numbers)
    depth = 0
    try:
        for token in tokenize.generate_tokens(lambda: next(source, "")):
            if token.type == tokenize.NEWLINE:
                break  # The statement ended without a colon: not a signature.
            if token.type != tokenize.OP:
                continue
            if token.string == ":" and depth == 0:
                return range(start, start + token.end[0])
            depth += (token.string in "([{") - (token.string in ")]}")
    except tokenize.TokenError:
        return numbers
    return ()


def _evidence(records, files, pins):
    keep = set(pins)
    for key, lines in files.items():
        if key[2].endswith((".py", ".pyi")):
            inside = _string_lines(lines)
            for start, text in lines.items():
                if start not in inside and SIGNATURE.match(text):
                    keep.update((*key, line) for line in _signature(lines, start))
    output, seen = [], set()
    for record in records:
        key = tuple(record[field] for field in IDENTITY)
        for line in range(record["start_line"], record["end_line"] + 1):
            if (*key, line) in seen:
                continue
            seen.add((*key, line))
            kept, text = (*key, line) in keep, files[key][line]
            last = output[-1] if output else None
            # Cap merged ranges so that each one stays readable by a single read operation.
            if (
                last
                and tuple(last[field] for field in IDENTITY) == key
                and last["end_line"] == line - 1
                and ("text" in last) == kept
                and line - last["start_line"] < MAX_READ_LINES
            ):
                last["end_line"] = line
                if kept:
                    last["text"] += "\n" + text
            else:
                item = dict(record, start_line=line, end_line=line, text=text)
                if not kept:
                    del item["text"]
                output.append(item)
    return output


def validate_options(target_tokens, strategy):
    if type(target_tokens) is not int or not 0 < target_tokens <= MAX_CONTEXT_TOKENS:
        raise ValueError("invalid target tokens")
    if strategy not in ("truncate", "window", "evidence"):
        raise ValueError("unknown strategy")


def pack(records, pins, counter, target_tokens, strategy):
    """Return records fitting the budget; ranges without text are indexes to read back.

    truncate/window keep the longest fitting prefix/suffix of whole records and ignore pins.
    evidence keeps pinned lines and Python signatures verbatim and folds every other line.
    """
    validate_options(target_tokens, strategy)

    def fits(output):
        value = compact(output)
        return (
            len(value.encode("utf-8")) <= MAX_BYTES
            and counter.count(value) <= target_tokens
        )

    if strategy == "evidence":
        files = {}
        for record in records:
            lines = files.setdefault(tuple(record[field] for field in IDENTITY), {})
            lines.update(
                zip(
                    range(record["start_line"], record["end_line"] + 1),
                    record["text"].split("\n"),
                    strict=True,
                )
            )
        if any(pin[3] not in files.get(pin[:3], {}) for pin in pins):
            raise ValueError("pinned line missing from records")
        if fits(records):
            return list(records)
        output = _evidence(records, files, pins)
        if not fits(output):
            raise ValueError("protected lines and index exceed budget")
        return output

    for dropped in range(len(records) + 1):
        output = (
            records[dropped:]
            if strategy == "window"
            else records[: len(records) - dropped]
        )
        if fits(output):
            return output
    raise ValueError("empty context exceeds budget")
