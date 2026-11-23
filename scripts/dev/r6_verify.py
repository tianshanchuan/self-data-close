#!/usr/bin/env python3
"""验证轮次看板新口径：提交 → 重启控制台 → 重跑一次轮次看板（复用最新门禁，不训练）→ 闭环产物入湖 → dbt。约 2 分钟。"""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b

P = "p-4b7204"
b.say("0 提交")
b.sh(["git", "add", "-A"], cwd=b.ROOT, check=False)
b.sh(["git", "commit", "-m", "fix: 轮次看板按「训练集+配方+基线」归并实验，重跑记为复现；marts 轮次表增加实验键与复现次数"], cwd=b.ROOT, check=False)
b.say("1 重启控制台")
b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
b.wait_url(b.API + "/api/config", 60, "控制台服务")
time.sleep(4)
b.say("2 重跑轮次看板（门禁与上一版看板都取最新）")
rid = b.run_job("loop.rounds", P, {}, "轮次看板（新口径）", expect=("pass", "warn"))
run = b.http("GET", f"/api/runs/{rid}").get("run") or {}
d = json.load(open(os.path.join(run["artifactsDir"], "loop", "rounds", "rounds.json"), encoding="utf-8"))
print(f"  {d['experiments']} 组实验 / {d['evaluations']} 次评测；本次：{d['latest']['action']}", flush=True)
for r in d["rounds"]:
    print(f"   第 {r['round']} 轮 {r['train_dataset']['label']} Δ={r['eval']['delta']} 复现 {r.get('replica_count')} 次 一致={r.get('replicas_consistent')}", flush=True)
ok = d["experiments"] == 2 and d["evaluations"] == 4 and all(r.get("replicas_consistent") for r in d["rounds"])
if not ok:
    b.die("轮次归并结果与预期（2 组实验 / 4 次评测 / 复现一致）不符")
b.say("3 闭环产物入湖 + dbt")
b.run_job("lakehouse.loop", P, {}, "闭环产物入湖（轮次表补列）")
b.run_job("quality.dbt", P, {"dataset": "latest"}, "dbt 质量门禁")
q = b.http("POST", "/api/query", {"sql": "SELECT round, train_label, delta, replica_count, replicas_consistent FROM iceberg.marts.rounds ORDER BY round"}, timeout=90)
print("  marts.rounds：", q.get("rows"), flush=True)
b.say("全部完成 ✓ 轮次看板已按实验口径归并")
