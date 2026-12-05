"""平台接入（S5）：14 张卡片、NOVEL 编排闭合、每个节点能生成脚本。

不依赖平台服务：作业目录直接从 jobs.js 求值，编排从 scripts/ds_sync.py 读。
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NOVEL_DIR = os.path.dirname(HERE)
ROOT = os.path.abspath(os.path.join(NOVEL_DIR, "..", ".."))

EXPECTED_CARDS = {
    "novel.check", "novel.ingest", "novel.holdout", "novel.dedup", "novel.filter",
    "novel.ledger", "novel.cpt-mix", "novel.sft-build", "novel.gate", "novel.cpt-train",
    "novel.sft", "novel.dpo", "novel.compare", "novel.loop",
}


def catalog():
    code = r"""
const fs = require("fs");
const mod = { exports: {} };
new Function("module", "exports", "process", "console", "require",
  fs.readFileSync("jobs.js", "utf8"))(mod, mod.exports, process, console, require);
const list = mod.exports.JOB_LIST || mod.exports;
process.stdout.write(JSON.stringify(list.map((j) => ({ id: j.id, params: (j.params || []).map((p) => p.key),
  assets: (j.assets || []).map((a) => ({ name: a.name, kind: a.kind })) }))));
"""
    r = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return {j["id"]: j for j in json.loads(r.stdout)}


def test_fourteen_novel_cards():
    cat = catalog()
    missing = EXPECTED_CARDS - set(cat)
    assert not missing, f"缺卡片：{sorted(missing)}"
    # 工作台方案第九节：资产类型新增 model 与 ledger
    assert any(a["kind"] == "ledger" for a in cat["novel.ledger"]["assets"]), "账本卡片缺 ledger 资产"
    for cid in ("novel.cpt-train", "novel.sft", "novel.dpo"):
        assert any(a["kind"] == "model" for a in cat[cid]["assets"]), f"{cid} 缺 model 资产"


def test_novel_pipeline_offline_check():
    r = subprocess.run([sys.executable, os.path.join(NOVEL_DIR, "check_pipeline.py")],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "节点依赖都在节点集合里：是" in r.stdout
    assert "每个节点都能生成脚本：是" in r.stdout
