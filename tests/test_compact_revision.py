import json
from pathlib import Path
import tempfile
import unittest

from adapter.repo_context import RepoContext
from adapter.repo_review import MockModel, TokenCounter
from adapter.repo_review_compact import reread, run_review
from scripts.replay_stopped_selection import mock_reply
from scripts.benchmark_compaction import fixture, execute, score, TARGET, ROOT, PATHS


class RevisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.repo = Path(tmp.name)
        cls.inputs, cls.ops = fixture(cls.repo)
        cls.counter = TokenCounter(ROOT / "configs/tokenizer-v41/tokenizer.json")
        (cls.repo / PATHS[0]).write_text("uncommitted")

    def context(self):
        pr = self.inputs["pr"]
        return RepoContext(self.repo, pr["base"], pr["head"], ["src"])

    def test_no_op_and_fail_closed(self):
        args = self.repo, self.inputs, self.ops, self.counter
        original, requests = execute(*args)
        trace, actual = execute(*args, target_tokens=6000)
        self.assertEqual(trace["status"], "ok")
        self.assertEqual(requests, actual)
        self.assertEqual(trace["tools"], original["tools"])
        trace, actual = execute(*args, target_tokens=1)
        self.assertEqual(trace["status"], "fallback")
        self.assertEqual(trace["usage_summary"]["calls_without_usage"], 0)
        self.assertEqual(actual, requests[:2])
        trace, actual = execute(
            self.repo, self.inputs, self.ops * 2, self.counter, target_tokens=TARGET
        )
        self.assertEqual(trace["status"], "fallback")
        self.assertEqual(len(actual), 2)
        self.assertEqual(trace["tools"][-1]["status"], "rejected")

    def test_index_validation_and_distortion(self):
        trace, requests = execute(
            self.repo, self.inputs, self.ops, self.counter, target_tokens=TARGET
        )
        self.assertEqual(trace["status"], "ok", trace["reason"])
        rows = json.loads(requests[-1]["messages"][-2]["content"].rsplit("\n", 1)[1])
        index = next(r for r in rows if "text" not in r)
        self.assertIn("diagnostic", reread(self.context(), index)["text"])
        for field, bad in (
            ("commit", "0" * 40),
            ("blob", "0" * 40),
            ("path", "judge/x"),
            ("end_line", 999),
        ):
            with self.assertRaises(ValueError):
                reread(self.context(), dict(index, **{field: bad}))
        row = dict(rows[0], start_line=2, end_line=3)
        self.assertEqual(score(self.context(), [row], set())["wrong"], 2)

    def test_search_pin_in_overlapping_read_and_empty_search(self):
        search = dict(
            tool="search",
            revision="head",
            directory="src/library",
            query="diagnostic 0 sample 50 ",
        )
        ops = [search, self.ops[0], dict(search, query="zero hits sentinel")]
        trace, requests = execute(
            self.repo, self.inputs, ops, self.counter, target_tokens=700
        )
        self.assertEqual(trace["status"], "ok", trace["reason"])
        content = requests[-1]["messages"][-2]["content"]
        self.assertIn("zero hits sentinel", content)
        rows = json.loads(content.split("\n")[2])
        hit = trace["tools"][0]["results"][0]
        self.assertIn(hit, rows)
        self.assertEqual(sum(r["end_line"] - r["start_line"] + 1 for r in rows), 92)

    def test_evaluator_checks_base_without_spending_reviewer_calls(self):
        context = self.context()
        base = context.commits["base"]
        (row,) = context._read(base, PATHS[0], 1, 1)
        indexes = []
        for line in range(2, 9):
            (entry,) = context._read(base, PATHS[0], line, line)
            entry.pop("text")
            indexes.append(entry)
        metrics = score(context, [row, *indexes], {(base, PATHS[0], 1)})
        self.assertEqual(
            (metrics["retained"], metrics["indexes"], metrics["wrong"]), (1, 7, 0)
        )
        self.assertEqual(context.trace, [])
        with self.assertRaisesRegex(ValueError, "stale"):
            score(context, [dict(indexes[0], blob="0" * 40)], set())
        with self.assertRaisesRegex(ValueError, "unrelated"):
            score(context, [dict(row, commit="0" * 40)], set())

    def test_indexes_alone_cannot_erase_candidates(self):
        # Only comments after the signatures and candidate ranges. The index fits.
        operations = [dict(op, start_line=3) for op in self.ops]
        model = MockModel(
            [
                mock_reply(dict(operations=operations, done=True)),
                mock_reply(dict(findings=[])),
            ]
        )
        result = run_review(self.repo, self.inputs, ["src"], self.counter, model)
        trace = result["trace"]
        self.assertTrue(4500 < trace["context_tokens"] <= 6000)
        self.assertEqual(trace["status"], "fallback")
        self.assertEqual(result["findings"], self.inputs)
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(trace["model_calls"][-1]["status"], "packing_rejected")
        self.assertEqual(trace["usage_summary"]["calls_without_usage"], 0)
        self.assertIn("visible", trace["reason"])

    def test_invalid_options_never_call_model(self):
        for options in (
            dict(strategy="bad"),
            dict(target_tokens=0),
            dict(target_tokens=True),
        ):
            model = MockModel([])
            with self.subTest(options=options), self.assertRaises(ValueError):
                run_review(
                    self.repo, self.inputs, ["src"], self.counter, model, **options
                )
            self.assertEqual(model.requests, [])

    def test_protected_content_rejection_never_sends_revision(self):
        model = MockModel([mock_reply(dict(operations=self.ops[:1], done=True))])
        result = run_review(
            self.repo, self.inputs, ["src"], self.counter, model, target_tokens=2
        )
        self.assertEqual(result["findings"], self.inputs)
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(
            result["trace"]["model_calls"][-1]["status"], "packing_rejected"
        )
