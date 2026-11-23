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
            for k in inputs:
                self.assertIn(k, input_keys(job), f"{name}.{k} 不是 {job} 的输入")
            seen.add(name)
        return seen

    def test_mainline(self):
        self.assertEqual(len(self.check(ds_sync.PIPELINE)), 25)

    def test_recipe(self):
        self.check(ds_sync.RECIPE)

    def test_pinned_requires_ingest(self):
        """review#1：用 pinned 的工作流必须先有入湖节点（smoke 没有，就不能用 pinned）"""
        for name, nodes in (("mainline", ds_sync.PIPELINE), ("recipe", ds_sync.RECIPE), ("smoke", ds_sync.SMOKE)):
            jobs_before = []
            for node in nodes:
                n, job, inputs = node[:3]
                if "pinned" in inputs.values():
                    self.assertIn("lakehouse.ingest", jobs_before, f"{name}.{n} 用了 pinned，但前面没有入湖节点")
                jobs_before.append(job)

    def test_smoke_export_latest(self):
        exp = next(n for n in ds_sync.SMOKE if n[0] == "export")
        self.assertEqual(exp[2].get("dataset"), "latest")


if __name__ == "__main__":
    unittest.main()
