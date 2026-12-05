#!/usr/bin/env python3
"""离线检查 NOVEL 编排（分阶段任务单 S5 的验收项）。

不连 DolphinScheduler、不启平台服务，只做四件事：

1. 节点名唯一；
2. 每个节点的上游都在节点集合里（依赖闭合）；
3. 每个节点的作业 id 在 jobs.js 的作业目录里，且节点覆写的参数都是该卡片声明过的参数；
4. 每个节点都能生成 shell 脚本（调 shell_for，不抛异常、脚本里带正确的作业 id）。

用法：
    <dataclose>/.venv/bin/python labs/novel/check_pipeline.py
退出码：0 通过；1 不通过。
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))


def load_catalog():
    """从 jobs.js 取作业目录（id → 参数 key 列表）。用 node 求值，避免用 Python 解析 JS。"""
    code = r"""
const fs = require("fs");
const mod = { exports: {} };
new Function("module", "exports", "process", "console", "require",
  fs.readFileSync("jobs.js", "utf8"))(mod, mod.exports, process, console, require);
const list = mod.exports.JOB_LIST || mod.exports;
const out = {};
for (const j of list) out[j.id] = (j.params || []).map((p) => p.key);
process.stdout.write(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"读 jobs.js 失败：{r.stderr.strip()[:400]}")
    return json.loads(r.stdout)


def load_novel():
    """导入 scripts/ds_sync.py，取 NOVEL 与 shell_for。"""
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import ds_sync  # noqa: E402  （顶层会读 .env，只读不改）
    return ds_sync.NOVEL, ds_sync.shell_for


def main():
    catalog = load_catalog()
    nodes, shell_for = load_novel()
    problems = []

    names = [n[0] for n in nodes]
    if len(names) != len(set(names)):
        dup = sorted({x for x in names if names.count(x) > 1})
        problems.append(f"节点名重复：{dup}")
    known = set(names)

    for node in nodes:
        name, job = node[0], node[1]
        ups = node[3] if len(node) > 3 else []
        overrides = node[5] if len(node) > 5 and node[5] else {}
        for u in ups:
            if u not in known:
                problems.append(f"{name} 的上游 {u} 不在节点集合里")
        if job not in catalog:
            problems.append(f"{name} 的作业 {job} 不在 jobs.js 里")
            continue
        bad = [k for k in overrides if k not in catalog[job]]
        if bad:
            problems.append(f"{name} 覆写了 {job} 没声明的参数：{bad}")
        try:
            script = shell_for(job, node[2] if len(node) > 2 else {}, "check", node[4] if len(node) > 4 else False,
                               overrides or None, node[6] if len(node) > 6 else None)
        except Exception as e:  # 生成脚本失败要暴露出来，不要静默跳过
            problems.append(f"{name} 生成脚本失败：{e}")
            continue
        if f"/api/jobs/{job}/run" not in script:
            problems.append(f"{name} 的脚本里没有调用 {job}")

    if problems:
        print(f"节点依赖都在节点集合里：否（{len(problems)} 处问题）")
        for p in problems:
            print(f"  - {p}")
        print("每个节点都能生成脚本：否")
        return 1

    print(f"节点依赖都在节点集合里：是（{len(nodes)} 个节点，依赖闭合、作业与参数都存在）")
    print(f"每个节点都能生成脚本：是（{len(nodes)}/{len(nodes)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
