import copy
import unittest

from adapter.context_compaction import compact, pack

COMMIT, BLOB = "a" * 40, "b" * 40


class CharCounter:
    """Fake counter: ten characters per token, rounded up."""

    def count(self, value):
        return -(-len(value) // 10)


def record(lines, start=1, path="src/a.py", commit=COMMIT, blob=BLOB, line_count=1000):
    return {
        "commit": commit,
        "blob": blob,
        "path": path,
        "line_count": line_count,
        "start_line": start,
        "end_line": start + len(lines) - 1,
        "text": "\n".join(lines),
    }


def pin(line, path="src/a.py", commit=COMMIT, blob=BLOB):
    return commit, blob, path, line


def filler(count):
    return [f"    value_{i} = {'x' * 60!r}" for i in range(count)]


def tokens(value):
    return CharCounter().count(compact(value))


def spans(output):
    return [(r["start_line"], r["end_line"], "text" in r) for r in output]


def covered(output):
    return [
        (r["commit"], r["blob"], r["path"], line)
        for r in output
        for line in range(r["start_line"], r["end_line"] + 1)
    ]


class ContextCompactionTest(unittest.TestCase):
    def evidence(self, records, pins=(), target=6000):
        before = copy.deepcopy(records)
        output = pack(records, set(pins), CharCounter(), target, "evidence")
        self.assertEqual(records, before)
        self.assertLessEqual(tokens(output), target)
        self.assertEqual(len(covered(output)), len(set(covered(output))))
        self.assertEqual(set(covered(output)), set(covered(records)))
        return output

    def folded(self, records, pins=()):
        """Compact with a budget just below the original size."""
        return self.evidence(records, pins, tokens(records) - 1)

    def test_fitting_input_is_unchanged_at_exact_budget(self):
        records = [
            record(filler(3)),
            record(filler(1), start=2),
        ]  # Overlap stays untouched.
        for strategy in ("truncate", "window", "evidence"):
            self.assertEqual(
                pack(records, {pin(2)}, CharCounter(), tokens(records), strategy),
                records,
            )
        self.assertEqual(pack([], set(), CharCounter(), 1, "evidence"), [])

    def test_truncate_and_window_keep_longest_whole_records_and_ignore_pins(self):
        records = [record(filler(n), path=f"src/{n}.py") for n in (1, 2, 3, 4)]
        for strategy, expected in (("truncate", records[:2]), ("window", records[2:])):
            missing = {pin(999)}
            target = tokens(expected)
            self.assertEqual(
                pack(records, missing, CharCounter(), target, strategy), expected
            )
            smaller = expected[:-1] if strategy == "truncate" else expected[1:]
            self.assertEqual(
                pack(records, missing, CharCounter(), target - 1, strategy), smaller
            )
            self.assertEqual(pack(records, missing, CharCounter(), 1, strategy), [])

    def test_evidence_keeps_pins_and_folds_the_rest(self):
        lines = filler(40)
        lines[9] = '\t"引号" \\ 原文  '
        source = record(lines, start=101)
        output = self.folded([source], {pin(110), pin(111)})
        self.assertEqual(
            spans(output), [(101, 109, False), (110, 111, True), (112, 140, False)]
        )
        self.assertEqual(
            output[1],
            dict(source, start_line=110, end_line=111, text="\n".join(lines[9:11])),
        )
        self.assertEqual(
            output[0],
            {
                "commit": COMMIT,
                "blob": BLOB,
                "path": "src/a.py",
                "line_count": 1000,
                "start_line": 101,
                "end_line": 109,
            },
        )

    def test_multiline_signatures_stop_at_closing_colon(self):
        lines = [
            "@decorator",
            "class Box(",
            "    Base,  # not the end:",
            "):",
            *filler(20),
            '    async def run(self, key=lambda: ")",',
            "                  *, size: int = 1,",
            "                  ) -> dict[str, int]:",
            '        """Body."""',
            *filler(20),
            "def one(): return 1",
            *filler(5),
        ]
        self.assertEqual(
            [span for span in spans(self.folded([record(lines)])) if span[2]],
            [(2, 4, True), (25, 27, True), (49, 49, True)],
        )

    def test_signature_cut_by_range_and_non_signatures(self):
        cut = ["def cut(", "    first,", "    second,"]
        prose = ["define(x)", "classes = 1", "def prose(x) has no colon", *filler(20)]
        output = self.folded([record(prose + cut)])
        self.assertEqual(spans(output), [(1, 23, False), (24, 26, True)])
        self.assertEqual(
            spans(self.folded([record(cut + filler(20), path="src/a.txt")])),
            [(1, 23, False)],
        )

    def test_signature_spans_adjacent_records(self):
        records = [
            record(filler(20) + ["def split("]),
            record(["    arg,", "):", *filler(20)], start=22),
        ]
        self.assertEqual(
            spans(self.folded(records)),
            [(1, 20, False), (21, 23, True), (24, 43, False)],
        )

    def test_pseudo_definition_in_string_does_not_pin_following_source(self):
        lines = ['DOC = """', "def pseudo_example(x", '"""', "def real():", *filler(20)]
        self.assertEqual(
            spans(self.folded([record(lines)])),
            [(1, 3, False), (4, 4, True), (5, 24, False)],
        )

    def test_pseudo_definition_in_closed_fstring_is_folded(self):
        bodies = {
            "function": ["def fake(x"],
            "class": ["class fake(x"],
            "interpolation": ["{value!r:>{width}}", "def fake(x", "{other}"],
            "escaped braces": ["{value}{{", "def fake(x"],
            "nested": ["{f'''", "def inner(x", "{value}", "'''}", "def fake(x"],
            "nested plain": ["{'''", "def inner(x", "'''}", "class fake(x"],
        }
        for name, body in bodies.items():
            for prefix in ("f", "rF"):
                with self.subTest(name, prefix=prefix):
                    lines = [f'x = {prefix}"""', *body, '"""']
                    lines += ["def real():", "    pass"]
                    real = 100 + len(lines) - 2
                    output = self.folded([record(lines + filler(20), start=100)])
                    self.assertEqual(
                        spans(output),
                        [
                            (100, real - 1, False),
                            (real, real, True),
                            (real + 1, real + 21, False),
                        ],
                    )
                    self.assertEqual(output[1]["text"], "def real():")

    def test_fstring_keeps_adjacent_signatures_and_pins(self):
        lines = [
            "def before(",
            '    x=f"{1:>3}",',
            "):",
            '    return f"""',
            "def fake(x",
            "class Fake(x",
            '"""',
            "class After:",
            *filler(20),
        ]
        output = self.folded([record(lines)], {pin(5)})
        self.assertEqual(
            [
                (r["start_line"], r["end_line"], r["text"])
                for r in output
                if "text" in r
            ],
            [
                (1, 3, "\n".join(lines[:3])),
                (5, 5, "def fake(x"),
                (8, 8, "class After:"),
            ],
        )

    def test_unconfirmed_fstring_never_hides_definitions(self):
        cases = {
            "unclosed": ['x = f"""', "def real():", *filler(20)],
            "unclosed outer": [
                "x = f\"\"\"{f'''",
                "def real():",
                "'''}",
                *filler(20),
            ],
            "opening not visible": ["text", "def real():", '"""', *filler(20)],
            "bad interpolation": ['x = f"""{(]}', "def real():", '"""', *filler(20)],
            "open interpolation": ['x = f"""{', "def real():", '"""', *filler(20)],
            "earlier error": ["x = )", "def real():", 'y = f"""', '"""', *filler(20)],
            "bad dedent": ["    if x:", "        y", "  z", "def real():", *filler(20)],
        }
        for name, lines in cases.items():
            with self.subTest(name):
                line = lines.index("def real():") + 1
                kept = [span for span in spans(self.folded([record(lines)])) if span[2]]
                self.assertEqual(kept, [(line, line, True)])

    def test_docstring_tail_is_not_a_string_opening(self):
        for tail in (
            prefix + marker
            for prefix in ("    text ", "    see (x) ", "    end. ", "    see ... ", "")
            for marker in ('f"""', '"""')
        ):
            with self.subTest(tail):
                lines = [tail, "def real():", '    """Doc."""', *filler(20)]
                output = self.folded([record(lines, start=50)])
                self.assertEqual(
                    spans(output), [(50, 50, False), (51, 51, True), (52, 72, False)]
                )

    def test_fstring_split_by_gap_is_not_confirmed(self):
        opening = record(['x = f"""', "def first():"])
        closing = ['"""', "def real():", *filler(20)]
        self.assertEqual(
            spans(self.folded([opening, record(closing, start=4)])),
            [(1, 1, False), (2, 2, True), (4, 4, False), (5, 5, True), (6, 25, False)],
        )
        self.assertEqual(
            spans(self.folded([opening, record(closing, start=3)])),
            [(1, 3, False), (4, 4, True), (5, 24, False)],
        )

    def test_overlaps_are_removed_in_input_order(self):
        lines = filler(40)
        records = [
            record(lines[9:10], start=10),
            record(lines[:1], path="src/b.py"),
            record(lines),
        ]
        output = self.folded(records, {pin(10)})
        self.assertEqual(
            [(r["path"], r["start_line"], r["end_line"]) for r in output],
            [
                ("src/a.py", 10, 10),
                ("src/b.py", 1, 1),
                ("src/a.py", 1, 9),
                ("src/a.py", 11, 40),
            ],
        )

    def test_identity_includes_commit_blob_and_path(self):
        records = [
            record(filler(10)),
            record(filler(10), start=11, commit="c" * 40),
            record(filler(10), start=21, commit="c" * 40, blob="d" * 40),
        ]
        self.assertEqual(
            spans(self.folded(records)),
            [(1, 10, False), (11, 20, False), (21, 30, False)],
        )
        with self.assertRaisesRegex(ValueError, "missing"):
            self.evidence(records, {pin(1, commit="c" * 40)})

    def test_merged_index_stays_within_one_read(self):
        records = [record(filler(150)), record(filler(150), start=151)]
        self.assertEqual(
            spans(self.folded(records)), [(1, 200, False), (201, 300, False)]
        )

    def test_missing_pin_fails_even_when_input_fits(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            self.evidence([record(filler(2))], {pin(3)})

    def test_protected_lines_or_index_over_budget_fail(self):
        records = [record(filler(20))]
        for pins, target in (({pin(n) for n in range(1, 20)}, 100), (set(), 5)):
            with self.assertRaisesRegex(ValueError, "exceed budget"):
                self.evidence(records, pins, target)

    def test_utf8_byte_cap_applies_independently_of_tokens(self):
        records = [record(["界" * 5000]), record(["界" * 5000], start=2)]
        self.assertLess(tokens(records), 6000)
        self.assertEqual(
            pack(records, set(), CharCounter(), 6000, "truncate"), records[:1]
        )
        self.assertEqual(
            pack(records, set(), CharCounter(), 6000, "window"), records[1:]
        )
        self.assertEqual(
            spans(self.evidence(records, {pin(1)})), [(1, 1, True), (2, 2, False)]
        )
        with self.assertRaisesRegex(ValueError, "exceed budget"):
            self.evidence(records, {pin(1), pin(2)})

    def test_invalid_budget_and_strategy(self):
        for target, strategy in ((0, "evidence"), (6001, "truncate"), (10, "other")):
            with self.assertRaises(ValueError):
                pack([], set(), CharCounter(), target, strategy)


if __name__ == "__main__":
    unittest.main()
