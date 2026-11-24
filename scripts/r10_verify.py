#!/usr/bin/env python3
"""P0–P3 迭代验证（约 50 分钟，含一次完整闭环主线：两轮训练）：
0 提交 → 1 重启控制台（作业规约 65 张卡）→ 2 同步 mainline（25 节点闭环）+ recipe（配方对照）
3 跑一次闭环主线 → 报告：两段都执行、生产级认证、门禁不过时发布跳过而非失败、dbt 含 pipeline 断言
4 失败路径：再起一次实例，训练开始后停止 → 自动补报告，判失败、写卡点
用法：python3 scripts/r10_verify.py [--skip-to 3|4] [--no-fail-path]
"""
import argparse, json, os, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b
from ds_sync import DSClient
P = "p-4b7204"
ap = argparse.ArgumentParser(); ap.add_argument("--skip-to", type=int, default=0); ap.add_argument("--no-fail-path", action="store_true"); a = ap.parse_args()

def orch(inst=None, wf=None):
    q = "&".join(x for x in [f"instance={inst}" if inst else "", f"workflow={wf}" if wf else ""] if x)
    return b.http("GET", f"/api/projects/{P}/orchestration" + (f"?{q}" if q else ""), timeout=60)

def wf_code(name):
    o = orch()
    w = next((w for w in o.get("workflows") or [] if w["name"] == name or w["name"].startswith(name + "-")), None)
    if not w: b.die(f"调度器里没有工作流 {name}")
    return w

def start(name):
    w = wf_code(name)
    before = {x["id"] for x in orch(wf=w["code"]).get("instances") or []}
    r = b.http("POST", f"/api/projects/{P}/orchestration/run", {"workflow": w["code"]}, timeout=60)
    if not r.get("ok"): b.die(f"启动 {name} 失败：{r}")
    for _ in range(40):
        time.sleep(3)
        new = [x for x in orch(wf=w["code"]).get("instances") or [] if x["id"] not in before and x["workflow"] == w["code"]]
        if new:
            print(f"  {name} 实例 #{new[0]['id']} 已启动", flush=True); return new[0]["id"], w
    b.die("2 分钟内没看到新实例")

def wait_report(inst, wf, limit):
    t0 = time.time(); last = ""
    while time.time() - t0 < limit:
        o = orch(inst, wf); st = (o.get("instance") or {}).get("state"); rp = o.get("report")
        done = sum(1 for n in (o.get("nodes") or {}).values() if n.get("state") == "SUCCESS")
        line = f"#{inst} {st} · 节点成功 {done}/{len(next(w for w in o['workflows'] if w['code'] == wf)['tasks'])} · 报告 {'v' + str(rp['version']) if rp else '—'}"
        if line != last: print(f"  [{int(time.time() - t0) // 60}m] {line}", flush=True); last = line
        if rp: return rp
        time.sleep(30)
    b.die(f"#{inst} {limit // 60} 分钟内没出报告")

if a.skip_to <= 0:
    b.say("0 单元 / 契约测试")
    t = subprocess.run(["bash", "scripts/test_all.sh"], cwd=b.ROOT, capture_output=True, text=True)
    print("\n".join(l for l in (t.stdout + t.stderr).splitlines() if l.strip().startswith(("ok", "not ok", "# pass", "# fail", "Ran", "OK", "FAILED", "全部通过")) )[-1500:], flush=True)
    if t.returncode != 0:
        print((t.stdout + t.stderr)[-3000:]); b.die("单元测试没通过，先修再提交")
    b.say("0 提交")
    b.sh(["git", "add", "-A"], cwd=b.ROOT, check=False)
    b.sh(["git", "commit", "-m", "fix(trust): 冠军基线按生产级发布放行、探索级沿链传递、发布双重确认；实例内版本固定（pinned）；旁路降级；冻结运行时可信度；单元/契约测试；实验室分区；告警、报告补录、配方对照；列表分页与 ETag"], cwd=b.ROOT, check=False)
    b.say("1 重启控制台")
    b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
    subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
    b.wait_url(b.API + "/api/config", 60, "控制台服务"); time.sleep(4)
    jobs = b.http("GET", "/api/jobs").get("jobs") or []
    print(f"  作业卡 {len(jobs)} 张", flush=True)
    b.say("2 同步工作流")
    for pl in ("mainline", "recipe"):
        rid = b.run_job("orchestrate.ds-sync", P, {}, f"同步 {pl}") if False else None
        r = b.http("POST", "/api/jobs/orchestrate.ds-sync/run", {"projectId": P, "pipeline": pl}, timeout=60)
        if not r.get("ok"): b.die(f"同步 {pl} 没启动：{r.get('error')}")
        rid = r["run"]["runId"]
        for _ in range(40):
            time.sleep(3)
            run = b.http("GET", f"/api/runs/{rid}").get("run") or {}
            if run.get("status") != "running": break
        tail = (b.http("GET", f"/api/runs/{rid}").get("logTail") or "").strip().splitlines()
        print("  " + next((l for l in reversed(tail) if "已同步" in l or "同步失败" in l), tail[-1] if tail else ""), flush=True)
        if run.get("status") != "success": b.die(f"同步 {pl} 失败：{b.API}/#/run/{rid}")
    w = wf_code("sdc-mainline"); print(f"  sdc-mainline {len(w['tasks'])} 节点", flush=True)
    if len(w["tasks"]) != 25: b.die("主线节点数不是 25")

if a.skip_to <= 3:
    b.say("3 跑一次闭环主线（两轮训练，约 35 分钟）")
    inst, w = start("sdc-mainline")
    rp = wait_report(inst, w["code"], 5400)
    d = b.http("GET", f"/api/projects/{P}/pipeline-reports/{rp['version']}"); r = d["report"]
    print(f"  v{rp['version']}：{r['verdict_zh']} —— {r['headline']}", flush=True)
    for x in r.get("summary", []): print("   · " + x["text"], flush=True)
    for s in r.get("self_checks", []): print(f"   自检 [{s['status']}] {s['label']}：{s['detail']}", flush=True)
    print(f"   结论等级：{'生产级' if r.get('production') else '探索级'}（生产级节点 {r['counts'].get('production')}/{r['counts']['ok']}）", flush=True)
    names = {n["name"]: n for n in r["nodes"]}
    bad = []
    if not (r["key"].get("ext") or {}).get("delta") is not None: bad.append("闭环段没有评测结果")
    if r["counts"]["failed"]: bad.append(f"有 {r['counts']['failed']} 个节点失败")
    rel = names.get("release") or {}
    print(f"   发布节点：{'已发布' if rel.get('runId') else '跳过（' + ('门禁未过或非生产级' if rel.get('skipped') else '未执行') + '）'}", flush=True)
    if not rel.get("runId") and not rel.get("skipped"): bad.append("发布节点既没执行也没标为跳过")
    q = b.http("POST", "/api/query", {"sql": f"SELECT instance_id, verdict, nodes_ok, nodes_total FROM iceberg.marts.pipeline_runs WHERE instance_id = '{inst}'"}, timeout=90)
    print(f"   marts.pipeline_runs：{q.get('rows')}", flush=True)
    dbt = names.get("dbt-marts") or {}
    print(f"   dbt-marts：{dbt.get('headline')}", flush=True)
    if bad: b.die("；".join(bad))

if a.skip_to <= 4 and not a.no_fail_path:
    b.say("4 失败路径：起一个实例，训练开始后停止")
    inst, w = start("sdc-mainline")
    tc = next(t["code"] for t in w["tasks"] if t["name"] == "train")
    t0 = time.time()
    while time.time() - t0 < 900:
        n = (orch(inst, w["code"]).get("nodes") or {}).get(tc)
        if n and n.get("runId"): break
        time.sleep(10)
    else: b.die("15 分钟内训练没开始")
    o = orch(inst, w["code"]); ds = DSClient(); ds.login()
    ds.req("POST", f"/projects/{o['dsProjectCode']}/executors/execute", {"processInstanceId": inst, "executeType": "STOP"})
    try: b.http("POST", f"/api/runs/{n['runId']}/kill", {}, timeout=30)
    except Exception: pass
    rp = wait_report(inst, w["code"], 900)
    r = b.http("GET", f"/api/projects/{P}/pipeline-reports/{rp['version']}")["report"]
    print(f"  v{rp['version']}：{r['verdict_zh']} —— {r['headline']}；卡点 {(r.get('blocker') or {}).get('name')}", flush=True)
    if r["verdict"] != "fail" or not r.get("blocker"): b.die("中断实例没判失败或没写卡点")
b.say(f"全部完成 ✓  页面：{b.API}/#/data/{P}")
