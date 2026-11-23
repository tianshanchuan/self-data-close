#!/usr/bin/env python3
"""验证第四批修复：提交代码 → 重启控制台 → 逐项实测（约 5 分钟，不训练）。
A1 湖仓互斥 · B2 ingest 读 .env · A2/A3 CI 口径 · B1/B4/B5/B6/B7 · C1/C3/C4 · sim.drive 归类
"""
import json, os, subprocess, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b

P = "p-4b7204"
fails = []


def check(name, ok, detail=""):
    print(f"  {'✓' if ok else '✗'} {name}{('：' + str(detail)) if detail != '' else ''}", flush=True)
    if not ok:
        fails.append(name)


b.say("0 提交当前代码（修复前快照 + 本批修复分两次提交）")
b.sh(["git", "add", "-A"], cwd=b.ROOT, check=False)
b.sh(["git", "commit", "-m", "fix(r4): 湖仓全局互斥、ingest 读 .env、CI 偏差校正与统一估计器、表资产入账、latest 回退、同版本重入湖清旧对象、导出容错、dbt SKIP 不放行、门禁退出码统一、Spark 失败判定、挖掘口径跟随训练"], cwd=b.ROOT, check=False)

b.say("1 重启控制台")
b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
b.wait_url(b.API + "/api/config", 60, "控制台服务")
time.sleep(5)

b.say("2 A1 湖仓作业全局互斥 + B2/B5 入湖")
r1 = b.http("POST", "/api/jobs/lakehouse.ingest/run", {"projectId": P, "inputs": {"dataset": "latest"}})
check("入湖已启动", bool(r1.get("ok")), r1.get("error", ""))
time.sleep(2)
r2 = b.http("POST", "/api/jobs/quality.dbt/run", {"projectId": P, "inputs": {"dataset": "latest"}})
check("入湖进行中时 dbt 被拒（409 互斥）", not r2.get("ok") and "互斥" in str(r2.get("error")), r2.get("error", "")[:80])
r3 = b.http("POST", "/api/jobs/lakehouse.read/run", {"projectId": P, "inputs": {"dataset": "latest"}})
check("入湖进行中时导出被拒", not r3.get("ok"), r3.get("error", "")[:80])
rid = r1.get("run", {}).get("runId")
while True:
    time.sleep(5)
    st = (b.http("GET", f"/api/runs/{rid}").get("run") or {}).get("status")
    if st and st != "running":
        break
log = b.http("GET", f"/api/runs/{rid}").get("logTail", "")
check("入湖成功（B2：凭据来自 .env）", st == "success", st)
check("B5：重入湖先清理旧对象", "清理该版本前缀下的旧对象" in log, "日志含清理记录" if "清理该版本前缀下的旧对象" in log else "日志未见清理")

b.say("3 C1/B7 dbt 门禁 + 按版本导出")
b.run_job("quality.dbt", P, {"dataset": "latest"}, "dbt（v9）")
b.run_job("lakehouse.read", P, {"dataset": "latest"}, "湖仓导出（B6/C4）")

b.say("4 A2/A3 评测 CI 口径")
b.run_job("eval.coco-map", P, {"lakehouse": "latest"}, "评测（湖仓导出 v9）", expect=("pass", "warn", "fail"))
runs = b.http("GET", f"/api/runs?project={P}&limit=5").get("runs") or []
ev = next(x for x in runs if x["jobId"] == "eval.coco-map")
art = ev.get("artifactsDir", "")
m = json.load(open(os.path.join(art, "eval", "coco", "coco_metrics.json"), encoding="utf-8"))
dc = m.get("delta_ci") or {}
pt, ci = (m.get("delta") or {}).get("mAP50"), (dc.get("mAP50") or {}).get("delta") or [None, None]
check("A3：Δ 点估计与 CI 同一估计器", (m.get("delta") or {}).get("mAP50_source", "").startswith("fast-exact"), (m.get("delta") or {}).get("mAP50_source"))
check("A2：点估计落在自己的 CI 内", ci[0] is not None and ci[0] - 1e-4 <= pt <= ci[1] + 1e-4, f"Δ={pt} CI={ci} 方法={(dc.get('delta') or {}).get('method')}")
check("A3：自检容差 1e-4", (dc.get("selfCheck") or {}).get("tol") == 1e-4, (dc.get("selfCheck") or {}).get("maxAbsDiff"))

b.say("5 归类与前端")
jobs = b.http("GET", f"/api/jobs?project={P}").get("jobs") or []
sd = next((j for j in jobs if j["id"] == "sim.drive"), {})
check("sim.drive 已移出主线", sd.get("track") != "ad", sd.get("track"))
dbt = next((j for j in jobs if j["id"] == "quality.dbt"), {})
check("C1：dbt 门禁退出码 3 = 判定不通过", dbt.get("gateExitCode") == 3, dbt.get("gateExitCode"))

if fails:
    b.die(f"{len(fails)} 项没通过：{'、'.join(fails)}")
b.say("全部通过 ✓ 第四批修复已生效（评测结论里 Δ 与 CI 现在同口径）")
