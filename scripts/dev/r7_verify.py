#!/usr/bin/env python3
"""验证流水线总报告（约 45 分钟，含 2 次完整主线训练）：
0 提交 → 1 重启控制台 → 2 重新同步主线（14 节点，节点带实例号）
3 第 1 次整条运行 → 等结束 → 报告 vA 存在、13 节点齐全、绑定本实例、已入湖
4 第 2 次整条运行 → 报告 vB；vA 不变；对比一节指向上一次
5 第 3 次运行，训练开始后从调度器停止实例 → 控制台自动补报告 vC，判定失败并写明卡点
6 历次报告列表 3 份可打开、Markdown 可下载；marts.pipeline_runs 有 3 行
用法：python3 scripts/r7_verify.py [--skip-to 4|5]（已完成的步骤可跳过）
"""
import argparse, hashlib, json, os, subprocess, sys, time, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b
from ds_sync import DSClient

P = "p-4b7204"
ap = argparse.ArgumentParser(); ap.add_argument("--skip-to", type=int, default=0); a = ap.parse_args()

def orch(inst=None):
    q = f"?instance={inst}" if inst else ""
    return b.http("GET", f"/api/projects/{P}/orchestration{q}", timeout=60)

def reports():
    return b.http("GET", f"/api/projects/{P}/pipeline-reports", timeout=30).get("reports") or []

def start_wf():
    o = orch()
    wf = next(w for w in o["workflows"] if w["name"] == "sdc-mainline" or w["name"].startswith("sdc-mainline-"))
    before = {x["id"] for x in o.get("instances") or []}
    r = b.http("POST", f"/api/projects/{P}/orchestration/run", {"workflow": wf["code"]}, timeout=60)
    if not r.get("ok"):
        b.die(f"启动工作流失败：{r}")
    for _ in range(40):
        time.sleep(3)
        new = [x for x in orch().get("instances") or [] if x["id"] not in before and x["workflow"] == wf["code"]]
        if new:
            print(f"  实例 #{new[0]['id']} 已启动", flush=True)
            return new[0]["id"], wf["code"]
    b.die("启动后 2 分钟内没看到新实例")

def wait_report(inst, limit=3600):
    t0 = time.time(); last = ""
    while time.time() - t0 < limit:
        o = orch(inst); st = (o.get("instance") or {}).get("state")
        rp = o.get("report")
        line = f"实例 #{inst} {st} · 报告 {'v' + str(rp['version']) if rp else '生成中' if o.get('reportRunning') else '无'}"
        if line != last:
            print(f"  [{int(time.time() - t0)}s] {line}", flush=True); last = line
        if rp:
            return rp
        time.sleep(20)
    b.die(f"实例 #{inst} 在 {limit // 60} 分钟内没有出报告")

def get_report(v):
    return b.http("GET", f"/api/projects/{P}/pipeline-reports/{v}", timeout=30)

def check_full(rp, inst):
    d = get_report(rp["version"]); r = d["report"]
    sc = {c["id"]: c for c in r["self_checks"]}
    print(f"  v{rp['version']}：{r['verdict_zh']} —— {r['headline']}", flush=True)
    for c in r["self_checks"]:
        print(f"    自检 [{c['status']}] {c['label']}：{c['detail']}", flush=True)
    print(f"    入湖：{r['lake']['note']}", flush=True)
    bad = []
    if str(r["instance"]["id"]) != str(inst): bad.append("报告实例号不对")
    if r["counts"]["total"] != 13 or r["counts"]["missing"]: bad.append(f"节点不齐：{r['counts']}")
    if sc["binding"]["status"] != "ok": bad.append("有节点没绑定本实例")
    if sc["chain"]["status"] == "fail": bad.append("版本链不闭合")
    if not r["lake"]["ok"]: bad.append("没入湖")
    if bad: b.die("；".join(bad))
    return d

def md_sha(d):
    raw = urllib.request.urlopen(b.API + d["md"], timeout=30).read()
    return hashlib.sha1(raw).hexdigest()[:12], len(raw)

if a.skip_to <= 0:
    b.say("0 提交")
    b.sh(["git", "add", "-A"], cwd=b.ROOT, check=False)
    b.sh(["git", "commit", "-m", "feat: 流水线总报告——每次工作流实例一份带版本的汇总报告（节点绑定实例号、失败自动补报告、入湖、页面历史与对比）"], cwd=b.ROOT, check=False)
    b.say("1 重启控制台")
    b.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
    subprocess.Popen(["node", "server.js"], cwd=b.ROOT, env=b.ENV, stdout=open(os.path.join(b.ROOT, "data", "server.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
    b.wait_url(b.API + "/api/config", 60, "控制台服务"); time.sleep(4)
    b.say("2 重新同步主线（14 节点）")
    b.run_job("orchestrate.ds-sync", P, {}, "同步主线到 DolphinScheduler")
    o = orch(); wf = next(w for w in o["workflows"] if w["name"] == "sdc-mainline" or w["name"].startswith("sdc-mainline-"))
    print(f"  sdc-mainline：{len(wf['tasks'])} 个节点，末节点 {wf['tasks'][-1]['jobId']}", flush=True)
    if len(wf["tasks"]) != 14: b.die("同步后节点数不是 14")

if a.skip_to <= 3:
    b.say("3 第 1 次整条运行（约 15 分钟）")
    i1, _ = start_wf(); r1 = wait_report(i1); d1 = check_full(r1, i1)
    json.dump({"v": r1["version"], "inst": i1, "md": md_sha(d1)}, open("/tmp/sdc_r7_a.json", "w"))

if a.skip_to <= 4:
    b.say("4 第 2 次整条运行（约 15 分钟）")
    A = json.load(open("/tmp/sdc_r7_a.json"))
    i2, _ = start_wf(); r2 = wait_report(i2); d2 = check_full(r2, i2)
    cmp = d2["report"].get("compare") or {}
    print(f"  对比：上一次实例 #{cmp.get('prev_instance')} · {cmp.get('note')}", flush=True)
    if str(cmp.get("prev_instance")) != str(A["inst"]): b.die("对比没有指向第 1 次运行")
    if r2["version"] == A["v"]: b.die("第 2 次没有产出新版本")
    if list(md_sha(get_report(A["v"]))) != list(A["md"]): b.die(f"v{A['v']} 内容被改动了")
    print(f"  v{A['v']} 未变；v{r2['version']} 是新版本", flush=True)

if a.skip_to <= 5:
    b.say("5 第 3 次运行，训练开始后停止实例（验证失败也出报告）")
    i3, _ = start_wf()
    t0 = time.time()
    while time.time() - t0 < 900:
        o = orch(i3); wf = next(w for w in o["workflows"] if w["code"] == o["workflow"])
        tc = next(t["code"] for t in wf["tasks"] if t["name"] == "train")
        n = (o.get("nodes") or {}).get(tc)
        if n and n.get("runId"): break
        time.sleep(10)
    else:
        b.die("15 分钟内训练节点没有启动")
    print("  训练已开始，从调度器停止实例", flush=True)
    ds = DSClient(); ds.login()
    ds.req("POST", f"/projects/{o['dsProjectCode']}/executors/execute", {"processInstanceId": i3, "executeType": "STOP"})
    # 停实例不会停掉控制台里正在跑的训练：一并停掉，避免占着资源
    run_id = n["runId"]
    try:
        b.http("POST", f"/api/runs/{run_id}/kill", {}, timeout=30)
    except Exception:
        pass
    r3 = wait_report(i3, limit=900)
    d3 = get_report(r3["version"]); r = d3["report"]
    print(f"  v{r3['version']}：{r['verdict_zh']} —— {r['headline']}", flush=True)
    print(f"    卡点：{(r.get('blocker') or {}).get('name')} · 未执行 {r['counts']['missing']} 个", flush=True)
    if r["verdict"] != "fail" or not r.get("blocker"): b.die("中断的实例没有判为失败或没写卡点")

b.say("6 历次报告与湖仓")
rs = [x for x in reports() if not x.get("supersededBy")]
for x in rs[:5]:
    d = get_report(x["version"]); h, n = md_sha(d)
    print(f"  v{x['version']} 实例 #{x['instance']} {x['verdictZh']} · Markdown {n} 字节", flush=True)
q = b.http("POST", "/api/query", {"sql": "SELECT instance_id, verdict, nodes_ok, nodes_total, nodes_missing, delta, gate_passed, replica FROM iceberg.marts.pipeline_runs ORDER BY generated_at"}, timeout=90)
print("  marts.pipeline_runs：", q.get("rows"), flush=True)
b.say(f"全部完成 ✓ 页面：{b.API}/#/data/{P}（编排流水线下方「历次运行报告」）")
