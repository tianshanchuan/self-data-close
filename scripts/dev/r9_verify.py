#!/usr/bin/env python3
"""流水线总报告 v2 模板：提交 → 重启控制台 → 重新生成实例 7 / 8 的报告 → 核对结构、图表、打包。约 1 分钟，不训练。"""
import io, json, os, subprocess, sys, time, urllib.request, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b
P = "p-4b7204"
b.say("0 提交")
b.sh(["git", "add", "-A"], cwd=b.ROOT, check=False)
b.sh(["git", "commit", "-m", "feat: 流水线总报告 v2 模板——执行摘要、过程总览（甘特）、分阶段结论（复用节点图表）、跨节点汇总（Δ 分解 / 历次趋势 / 可信度矩阵）、行动项、Markdown+图表打包"], cwd=b.ROOT, check=False)
b.say("1 重启控制台")
b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
b.wait_url(b.API + "/api/config", 60, "控制台服务"); time.sleep(4)
for inst in ("7", "8"):
    b.say(f"2 重新生成实例 #{inst} 的总报告（v2 模板）")
    r = b.http("POST", "/api/jobs/pipeline.report/run", {"projectId": P, "instance": inst}, timeout=90)
    if not r.get("ok"): b.die(f"没有启动：{r.get('error')}")
    rid = r["run"]["runId"]
    for _ in range(60):
        time.sleep(3)
        run = b.http("GET", f"/api/runs/{rid}").get("run") or {}
        if run.get("status") != "running": break
    log = b.http("GET", f"/api/runs/{rid}").get("logTail") or ""
    print("\n".join(l for l in log.splitlines() if l.strip().startswith(("实例", "渲染", "打包", "自检", "已写入", "未入湖")) or "渲染" in l or "打包" in l)[-1500:], flush=True)
    if run.get("status") != "success": b.die(f"实例 #{inst} 报告生成失败，日志：{b.API}/#/run/{rid}")
rs = [x for x in b.http("GET", f"/api/projects/{P}/pipeline-reports").get("reports") if not x.get("supersededBy")]
b.say("3 核对")
for x in rs:
    if str(x["instance"]) not in ("7", "8"): continue
    d = b.http("GET", f"/api/projects/{P}/pipeline-reports/{x['version']}"); r = d["report"]
    nch = sum(len(n["charts"]) for s in r.get("stages", []) for n in s["nodes"])
    z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(f"{b.API}/api/projects/{P}/pipeline-reports/{x['version']}/bundle.zip", timeout=30).read()))
    svgs = [n for n in z.namelist() if n.endswith(".svg")]
    print(f"  v{x['version']} 实例 #{x['instance']}：schema {r.get('schema')} · 摘要 {len(r.get('summary', []))} 句 · 阶段 {len(r.get('stages', []))} · 节点图表 {nch} · 汇总图 {list((r.get('overview') or {}).keys())} · 行动 {len(r.get('actions', []))} · zip 内 {len(svgs)} 张 SVG", flush=True)
    if r.get("schema") != 2 or len(r.get("stages", [])) < 5 or nch < 10 or not svgs: b.die("v2 结构不完整")
b.say(f"全部完成 ✓ 打开 {b.API}/#/data/{P}，实例选 #7 / #8，点「打开总报告」")
