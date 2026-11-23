#!/usr/bin/env python3
"""验证第三批修复（#1 #2 #3 #4 #6 #7）：提交代码 → 重启控制台 → 逐项实测。
用法：python3 scripts/r3_verify.py
"""
import json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b

P = "p-4b7204"
fails = []


def check(name, ok, detail=""):
    print(f"  {'✓' if ok else '✗'} {name}{('：' + detail) if detail else ''}", flush=True)
    if not ok:
        fails.append(name)


b.say("0 提交代码")
if b.sh(["git", "status", "--porcelain"], cwd=b.ROOT, check=False).stdout.strip():
    b.sh(["git", "add", "-A"], cwd=b.ROOT)
    b.sh(["git", "commit", "-m", "fix: 快照复核标记、训练/评测同版本、报告-marts 对账、dbt 按版本、编辑器开发模式、去硬编码"], cwd=b.ROOT, check=False)

b.say("1 重启控制台")
b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
b.wait_url(b.API + "/api/config", 60, "控制台服务")
cfg = b.http("GET", "/api/config")
time.sleep(5)

b.say("2 #7 配置不再写死")
check("dataclose 目录来自 .env / 自动发现", bool(cfg.get("dataclose")) and os.path.isfile(os.path.join(cfg["dataclose"], "start.sh")), cfg.get("dataclose", ""))
jobs = b.http("GET", f"/api/jobs?project={P}").get("jobs") or []
check("作业定义里没有写死的代理地址", "7897" not in json.dumps(jobs))

b.say("3 #6 网页编辑器默认只读")
check("开发模式关闭", cfg.get("devMode") is False, f"devMode={cfg.get('devMode')}")
code = b.http("GET", "/api/code/list").get("entries") or []
check("代码目录里没有可编辑条目", not any(e.get("editable") for e in code), f"{len(code)} 个文件")
r = b.http("POST", "/api/code/save", {"path": "scripts/dbt_gate.py", "content": "x"})
check("保存接口拒绝写入", not r.get("ok"), r.get("error", "")[:60])

b.say("4 #4 dbt 按版本门禁")
b.run_job("quality.dbt", P, {"dataset": "latest"}, "dbt（作用域 = dataset.coco 最新版）")
rid = b.run_job("lakehouse.read", P, {"dataset": "latest"}, "湖仓导出 dataset.coco（应被该版本的门禁放行）")
check("按版本门禁放行导出", bool(rid))

b.say("5 #2 训练/评测同一数据集版本  +  #3 报告-marts 对账")
b.run_job("eval.coco-map", P, {"lakehouse": "latest"}, "评测（湖仓导出 v9，权重默认最新）", expect=("pass", "warn", "fail"))
runs = b.http("GET", f"/api/runs?project={P}&limit=10").get("runs") or []
ev = next((x for x in runs if x["jobId"] == "eval.coco-map"), None)
c = b.http("GET", f"/api/runs/{ev['runId']}/conclusion").get("conclusion") or {}
cs = (c.get("checks") or {}).get("consistency") or {}
check("评测记录了数据集版本一致性", bool(cs) and cs.get("ok") is True, json.dumps([m.get("same") for m in cs.get("models", [])]))
b.run_job("eval.slices", P, {}, "切片评测", expect=("pass", "warn", "fail"))
b.run_job("eval.regression", P, {}, "发布门禁", expect=("pass", "fail"))
b.run_job("lakehouse.loop", P, {}, "闭环产物入湖（含对账）")
runs = b.http("GET", f"/api/runs?project={P}&limit=10").get("runs") or []
lp = next((x for x in runs if x["jobId"] == "lakehouse.loop"), None)
c = b.http("GET", f"/api/runs/{lp['runId']}/conclusion").get("conclusion") or {}
rc = (c.get("checks") or {}).get("reconcile") or {}
check("报告与 marts 对账一致", rc.get("ok") is True, f"{rc.get('fields')} 个字段，不一致 {rc.get('mismatches')}")

b.say("6 #1 没有快照的旧结论被标记")
allruns = b.http("GET", "/api/runs?limit=300").get("runs") or []
old = next((x for x in allruns if x["runId"].startswith("f2bd5c8b")), None)
if old:
    c = b.http("GET", f"/api/runs/{old['runId']}/conclusion").get("conclusion") or {}
    lv = (c.get("trust") or {}).get("level")
    ck = next((k for k in (c.get("trust") or {}).get("checks", []) if k.get("id") == "snapshot"), None)
    # 没有产物的旧运行只有「仅执行」结论（level=none），同样不会被当成可信结论
    check("无快照的旧运行不会被当成可信结论", lv in ("untrusted", "none") and (lv == "none" or (ck and ck.get("status") == "fail")), (c.get("trust") or {}).get("label", ""))
else:
    check("找到无快照的旧运行 f2bd5c8b", False)

if fails:
    b.die(f"{len(fails)} 项没通过：{'、'.join(fails)}")
b.say("全部通过 ✓ 第三批修复已生效")
