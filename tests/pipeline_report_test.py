"""流水线总报告的口径测试：python3 -m unittest tests/pipeline_report_test.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import pipeline_report as pr  # noqa: E402


class CompareRows(unittest.TestCase):
    def test_gate_none_shows_dash(self):
        cur = {"key": {"gate_passed": None}, "warnings": []}
        prev = {"key": {"gate_passed": False}, "warnings": []}
        row = next(x for x in pr.compare(cur, prev)["rows"] if x["field"] == "门禁")
        self.assertEqual(row["cur"], "—")
        self.assertEqual(row["prev"], "不通过")


class DbtState(unittest.TestCase):
    def node(self, verdict):
        return {"nodes_full": [{"jobId": "quality.dbt", "runId": "x", "verdict": verdict}]}

    def test_structured_verdict(self):
        self.assertEqual(pr.dbt_state(self.node("pass")), "通过")
        self.assertEqual(pr.dbt_state(self.node("fail")), "未通过")
        self.assertEqual(pr.dbt_state({"nodes_full": []}), "未执行")


class Trend(unittest.TestCase):
    def test_missing_target_is_none_not_zero(self):
        r = {"nodes_full": [], "key": {"delta": -0.02, "target": None}, "instance": {"id": 3}, "compare": None,
             "history": [{"instance": 1, "delta": -0.01, "target": {"delta": -0.03}}]}
        ch = pr.overview_charts(r)
        vals = ch["trend"]["series"][1]["values"]
        self.assertEqual(vals, [-0.03, None])


class Stages(unittest.TestCase):
    def test_closed_loop_nodes_grouped_by_name(self):
        nodes = [{"name": n, "jobId": j} for n, j in [("ingest", "lakehouse.ingest"), ("train", "train.yolo-ft"), ("mine", "mine.hard"),
                                                     ("train-ext", "train.yolo-ft"), ("gate-ext", "eval.regression"), ("dbt-marts", "quality.dbt")]]
        got = {sid: [n["name"] for n in mem] for sid, _, mem in pr.stage_of(nodes)}
        self.assertEqual(got["train"], ["train"])
        self.assertIn("train-ext", got["loop"])
        self.assertIn("gate-ext", got["loop-eval"])
        self.assertEqual(got["store"], ["dbt-marts"])


class StageVerdicts(unittest.TestCase):
    """done（仅执行）不再与 pass 同权重：只有执行、没校验数据合格性的阶段判 insufficient。"""

    @staticmethod
    def node(name, verdict):
        return {"name": name, "jobId": name, "runId": "r1", "verdict": verdict}

    def test_all_done_stage_is_insufficient_not_pass(self):
        verdict, _ = pr.stage_summary("other", [self.node("a", "done"), self.node("b", "done")], {})
        self.assertEqual(verdict, "insufficient")

    def test_done_does_not_mask_pass_and_fail_dominates(self):
        verdict, _ = pr.stage_summary("other", [self.node("a", "done"), self.node("b", "pass")], {})
        self.assertEqual(verdict, "pass")
        verdict, _ = pr.stage_summary("other", [self.node("a", "pass"), self.node("b", "fail")], {})
        self.assertEqual(verdict, "fail")


if __name__ == "__main__":
    unittest.main()
