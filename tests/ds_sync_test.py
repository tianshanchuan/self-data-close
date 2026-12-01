"""工作流定义测试：python3 -m unittest tests/ds_sync_test.py（不连调度器）"""
import os
import re
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.environ.setdefault("SDC_ORCH_TOKEN", "test")
import ds_sync  # noqa: E402

JOBS = open(os.path.join(ROOT, "jobs.js"), encoding="utf-8").read()


def input_keys(job):
    i = JOBS.find(f'id: "{job}"')
    b = JOBS[i:JOBS.find("\n  },", i)]
    m = re.findall(r"inputs: .*", b)
    return set(re.findall(r'key: "(\w+)"', m[0])) if m else set()


class Workflows(unittest.TestCase):
    def check(self, nodes):
        seen = set()
        for node in nodes:
            name, job, inputs, ups = node[:4]
            for u in ups:
                self.assertIn(u, seen, f"{name} 依赖未定义的 {u}")
            for k, v in inputs.items():
                self.assertIn(k, input_keys(job), f"{name}.{k} 不是 {job} 的输入")
                if isinstance(v, str) and v.startswith("instance:"):
                    self.assertIn(v.split(":", 1)[1], seen, f"{name}.{k} 引用的节点 {v} 不在它之前")
            seen.add(name)
        return seen

    def test_mainline(self):
        self.assertEqual(len(self.check(ds_sync.PIPELINE)), 33)

    def test_surround(self):
        """环视闭环各节点输入 key 合法、上游已定义；nuscenes 取代基础 dataset。"""
        self.check(ds_sync.SURROUND)
        nodes = {n[0]: n for n in ds_sync.SURROUND}
        self.assertEqual(nodes["ingest"][2].get("nuscenes"), "latest")
        self.assertIn("build", nodes["ingest"][3])

    def test_round2_baseline_is_round1(self):
        nodes = {n[0]: n for n in ds_sync.PIPELINE}
        for arm in ("eval-ext", "eval-rand"):
            self.assertEqual(nodes[arm][2].get("baseweight"), "instance:train", f"{arm} 的基线应为第一轮 train 权重")

    def test_target_slice_fixed(self):
        nodes = {n[0]: n for n in ds_sync.PIPELINE}
        for n in ("requirement", "gate", "gate-ext"):
            self.assertEqual((nodes[n][5] if len(nodes[n]) > 5 else {}).get("targetslice"), "small", f"{n} 目标切片应固定为 small")

    def test_arms_serial(self):
        """定向组与随机组训练串行（单 MPS）：随机组起点在定向组评测之后"""
        nodes = {n[0]: n for n in ds_sync.PIPELINE}
        self.assertTrue({"slices-ext", "shift-ext"} & set(nodes["extend-rand"][3]))

    def test_recipe(self):
        self.check(ds_sync.RECIPE)

    def test_pinned_requires_ingest(self):
        """review#1：用 pinned 的工作流必须先有入湖节点（smoke 没有，就不能用 pinned）"""
        for name, nodes in (("mainline", ds_sync.PIPELINE), ("recipe", ds_sync.RECIPE), ("smoke", ds_sync.SMOKE), ("surround", ds_sync.SURROUND), ("grok", ds_sync.GROK)):
            jobs_before = []
            for node in nodes:
                n, job, inputs = node[:3]
                if "pinned" in inputs.values():
                    self.assertIn("lakehouse.ingest", jobs_before, f"{name}.{n} 用了 pinned，但前面没有入湖节点")
                jobs_before.append(job)

    def test_smoke_export_latest(self):
        exp = next(n for n in ds_sync.SMOKE if n[0] == "export")
        self.assertEqual(exp[2].get("dataset"), "latest")

    def test_grok_chain(self):
        """Grokking 是独立工作流，不插入检测主线；扫描排在训练后面，中文判定算通过。"""
        self.check(ds_sync.GROK)
        self.assertEqual(len(ds_sync.PIPELINE), 33)
        nodes = {n[0]: n for n in ds_sync.GROK}
        self.assertEqual(nodes["grok-train"][2].get("dataset"), "instance")
        self.assertEqual(nodes["grok-curve"][2].get("train"), "instance")
        self.assertIn("grok-curve", nodes["grok-sweep"][3])
        script = ds_sync.shell_for("grok.train", {"dataset": "instance"}, "p-test", False, nodes["grok-train"][5], nodes["grok-train"][6])
        self.assertIn("已顿悟", script)
        self.assertIn("尚未顿悟", script)
        self.assertIn("训练不足", script)
        self.assertIn('\'"verdict":"[^"]*"\'', script)
        self.assertNotIn("pass|warn|fail", script)


if __name__ == "__main__":
    unittest.main()
