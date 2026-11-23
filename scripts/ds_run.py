#!/usr/bin/env python3
"""让 DolphinScheduler 真跑一次：
1 体检：调度器在不在、容器里有没有 curl（没有就装）、容器能不能回调控制台（host.docker.internal:8400）
2 冒烟（默认）：同步并运行 2 节点工作流 sdc-smoke（dbt 按版本门禁 → 湖仓导出），几分钟
3 --full：运行主线工作流 sdc-mainline（13 节点，含训练，约 30–60 分钟）
运行期间每 10 秒打印各节点状态；失败节点打印调度器里的任务日志。
用法：python3 scripts/ds_run.py [--full] [--project p-4b7204]
"""
import argparse, json, os, sys, time, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as b  # noqa: E402
from ds_sync import DSClient  # noqa: E402

CT = "ds-server"


def probe():
    b.say("1 体检：调度器 / curl / 回调通路")
    ui = os.environ.get("DS_API", "http://127.0.0.1:12345") + "/dolphinscheduler/ui/"
    try:
        urllib.request.urlopen(ui, timeout=5)
    except Exception:  # noqa: BLE001
        b.sh("./start.sh scheduler", cwd=b.WORK, check=False)
        b.wait_url(ui, 300, "DolphinScheduler")
    print("  ✓ 调度器在线", flush=True)
    if b.sh(["docker", "exec", CT, "sh", "-c", "command -v curl"], check=False).returncode != 0:
        print("  容器里没有 curl，安装中…", flush=True)
        b.sh(["docker", "exec", "-u", "root", CT, "sh", "-c",
              "(apt-get update -qq && apt-get install -y -qq curl) || (apk add --no-cache curl) || (microdnf install -y curl) || (yum install -y curl)"],
             check=False, timeout=600)
        if b.sh(["docker", "exec", CT, "sh", "-c", "command -v curl"], check=False).returncode != 0:
            b.die("调度器容器里装不上 curl（无网络或包管理器不可用）")
        print("  ✓ 已安装 curl（容器重建后需重装，重跑本脚本即可）", flush=True)
    else:
        print("  ✓ 容器里有 curl", flush=True)
    tok = os.environ.get("SDC_ORCH_TOKEN", "")
    api = os.environ.get("SDC_API_FOR_DS", "http://host.docker.internal:8400")
    p = b.sh(["docker", "exec", CT, "sh", "-c",
              f"curl -s -o /dev/null -w '%{{http_code}}' -H 'X-SDC-Token: {tok}' {api}/api/runs/__probe__/conclusion"], check=False)
    code = (p.stdout or "").strip()[-3:]
    # 404 = 通路通、令牌放行（运行不存在）；403 = 通但被拒；000 = 不通
    if code == "404":
        print(f"  ✓ 容器能回调控制台（{api}，令牌放行）", flush=True)
    elif code == "403":
        b.die("容器能连到控制台，但被拒（403）：检查 .env 的 SDC_ORCH_TOKEN，并确认控制台已重启加载 .env")
    else:
        b.die(f"容器连不到控制台（HTTP {code or '000'}）：{api}。Docker Desktop 一般支持 host.docker.internal；"
              "若控制台只监听 127.0.0.1 而容器连不上，在 .env 设 DASHBOARD_HOST=0.0.0.0 并重启控制台（Host 白名单仍会拦外部访问）")


def run_wf(ds, pc, wf_code, name):
    b.say(f"3 运行工作流 {name}")
    form = {"processDefinitionCode": wf_code, "scheduleTime": "", "failureStrategy": "END", "warningType": "NONE",
            "warningGroupId": 0, "execType": "START_PROCESS", "taskDependType": "TASK_POST", "runMode": "RUN_MODE_SERIAL",
            "processInstancePriority": "MEDIUM", "workerGroup": "default", "dryRun": 0, "testFlag": 0}
    try:
        ds.req("POST", f"/projects/{pc}/executors/start-process-instance", form)
    except RuntimeError as e:
        print(f"  首次启动被拒（{e}），改用显式调度时间重试", flush=True)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        form["scheduleTime"] = json.dumps({"complementStartDate": now, "complementEndDate": now})
        ds.req("POST", f"/projects/{pc}/executors/start-process-instance", form)
    time.sleep(3)
    inst = None
    for _ in range(20):
        lst = ds.req("GET", f"/projects/{pc}/process-instances", query={"pageNo": 1, "pageSize": 5, "processDefineCode": wf_code}) or {}
        tl = lst.get("totalList") or []
        if tl:
            inst = tl[0]
            break
        time.sleep(3)
    if not inst:
        b.die("工作流已提交，但查不到实例")
    iid = inst["id"]
    print(f"  实例 {iid} 已启动：{os.environ.get('DS_UI', '')}", flush=True)
    last = ""
    t0 = time.time()
    while True:
        time.sleep(10)
        pi = ds.req("GET", f"/projects/{pc}/process-instances/{iid}") or {}
        st = pi.get("state")
        tis = (ds.req("GET", f"/projects/{pc}/task-instances", query={"processInstanceId": iid, "pageNo": 1, "pageSize": 50}) or {}).get("totalList") or []
        line = " · ".join(f"{t['name']}={t['state']}" for t in sorted(tis, key=lambda t: t.get("startTime") or ""))
        if line != last:
            print(f"  [{int(time.time() - t0)}s] {st} | {line}", flush=True)
            last = line
        if st in ("SUCCESS", "FAILURE", "STOP", "KILL", "PAUSE"):
            break
    for t in tis:
        if t["state"] in ("FAILURE", "KILL", "NEED_FAULT_TOLERANCE"):
            try:
                lg = ds.req("GET", "/log/detail", query={"taskInstanceId": t["id"], "skipLineNum": 0, "limit": 400}) or {}
                txt = lg.get("message") if isinstance(lg, dict) else str(lg)
            except Exception as e:  # noqa: BLE001
                txt = f"(取日志失败：{e})"
            print(f"\n  ── 失败节点 {t['name']} 的日志（末尾）──\n" + "\n".join(str(txt or "").splitlines()[-25:]), flush=True)
    return st, tis


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--project", default="p-4b7204")
    a = ap.parse_args()
    b.wait_url(b.API + "/api/config", 30, "控制台服务")
    probe()
    pipe = "mainline" if a.full else "smoke"
    b.say(f"2 同步工作流（{pipe}）")
    # 同步报告是项目本地临时产物：写项目根的 tmp/（data/ 外迁后 data/tmp 指向项目外，工具链沙箱会拦 rename）
    tmp_dir = os.path.join(b.ROOT, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    sync_out = os.path.join(tmp_dir, f"ds_sync_{pipe}.json")
    b.sh([sys.executable, os.path.join(b.ROOT, "scripts", "ds_sync.py"), "--out",
          sync_out, "--project-id", a.project, "--pipeline", pipe])
    rep = json.load(open(sync_out, encoding="utf-8"))
    ds = DSClient()
    ds.login()
    st, tis = run_wf(ds, rep["projectCode"], rep["workflowCode"], rep["workflow"])
    if st != "SUCCESS":
        b.die(f"工作流结束状态 {st}")
    runs = b.http("GET", f"/api/runs?project={a.project}&limit={len(tis) + 5}").get("runs") or []
    b.say("4 控制台里由调度器触发的运行")
    for r in runs[: len(tis)]:
        c = r.get("conclusion") or {}
        print(f"  {r['runId'][:8]} {r['jobId']:<20} {r['status']:<8} {c.get('verdict')} · {c.get('trust')}", flush=True)
    b.say("全部完成 ✓ DolphinScheduler 已真实驱动控制台作业" + ("" if a.full else "（冒烟通过；跑完整主线：python3 scripts/ds_run.py --full）"))


if __name__ == "__main__":
    main()
