#!/usr/bin/env python3
"""提交代码 → 重启控制台 → 核对被改写的历史结论已恢复。"""
import os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b

b.say("1 提交代码")
if b.sh(["git", "status", "--porcelain"], cwd=b.ROOT, check=False).stdout.strip():
    b.sh(["git", "add", "-A"], cwd=b.ROOT)
    b.sh(["git", "commit", "-m", "feat: .env/SQLite/评测站/真实回流+CVAT/DS 编排；fix: 结论重建只读本次运行快照"], cwd=b.ROOT, check=False)
b.say("2 重启控制台")
b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
b.wait_url(b.API + "/api/config", 60, "控制台服务")
time.sleep(5)
b.say("3 核对历史结论")
runs = b.http("GET", "/api/runs?project=p-4b7204&limit=300").get("runs") or []
want = {"c0441867": "dataset.coco v9", "0cf6d678": "dataset.coco v9"}
bad = 0
for r in runs:
    k = r["runId"][:8]
    if k in want:
        c = b.http("GET", f"/api/runs/{r['runId']}/conclusion").get("conclusion") or {}
        h = (c.get("headline") or {}).get("zh", "")
        ok = want[k] in h
        bad += not ok
        print(f"  {'✓' if ok else '✗'} {k} {r['jobId']}：{h[:90]}", flush=True)
if bad:
    b.die("仍有历史结论不对")
b.say("完成 ✓ 历史结论已按各自的版本快照恢复")
