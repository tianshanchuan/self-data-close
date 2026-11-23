#!/usr/bin/env python3
"""一键重新入湖：提交代码 → 重建湖仓栈 → 重启控制台 → 入湖 v9 → 闭环产物入湖（门禁 v6）→ dbt → 湖仓导出 v9 → 重启验证持久化。
用法：python3 scripts/reingest.py [--dataset v9] [--gate v6] [--project p-4b7204] [--skip-verify]
任何一步失败立即停止，并打印原因。
"""
import argparse, json, os, subprocess, sys, time, urllib.request, urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = __import__("_common").dataclose_dir()
API = "http://127.0.0.1:8400"
TRINO = "http://127.0.0.1:8090"
ENV = dict(os.environ, PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:" + os.environ.get("PATH", ""))


def say(msg):
    print(f"\n\033[1;34m▶ {msg}\033[0m", flush=True)


def die(msg):
    print(f"\n\033[1;31m✗ {msg}\033[0m\n把上面这段输出发给 AWS Quick 即可继续排查。", flush=True)
    sys.exit(1)


def sh(cmd, cwd=None, check=True, timeout=1800):
    print("  $ " + (cmd if isinstance(cmd, str) else " ".join(cmd)), flush=True)
    p = subprocess.run(cmd, cwd=cwd, env=ENV, shell=isinstance(cmd, str), capture_output=True, text=True, timeout=timeout)
    out = (p.stdout + p.stderr).strip()
    if out:
        print("    " + "\n    ".join(out.splitlines()[-15:]), flush=True)
    if check and p.returncode != 0:
        die(f"命令失败（退出码 {p.returncode}）")
    return p


def http(method, path, body=None, base=API, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except Exception:
            return {"ok": False, "error": f"HTTP {e.code}"}


def wait_url(url, secs, what):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                txt = r.read().decode()
                if "trino" in url and '"starting":true' in txt.replace(" ", ""):
                    raise RuntimeError("starting")
                return True
        except Exception:
            time.sleep(3)
    die(f"{what} 在 {secs}s 内没有就绪（{url}）")


def restart_lake():
    sh("./stop.sh lakehouse", cwd=WORK)
    sh("./start.sh lakehouse", cwd=WORK)
    wait_url(TRINO + "/v1/info", 240, "Trino")
    wait_url("http://127.0.0.1:8181/v1/config", 120, "Iceberg REST")
    time.sleep(5)


def run_job(job, project, inputs, label, expect=("pass",)):
    say(f"{label}（{job}）")
    r = http("POST", f"/api/jobs/{job}/run", {"projectId": project, "inputs": inputs})
    if not r.get("ok"):
        die(f"{label} 没有启动：{r.get('error')}")
    rid = r["run"]["runId"]
    print(f"  已启动 run {rid}", flush=True)
    t0, last = time.time(), ""
    while True:
        time.sleep(5)
        d = http("GET", f"/api/runs/{rid}")
        run = d.get("run") or {}
        st = run.get("status")
        tail = (d.get("logTail") or "").strip().splitlines()[-1:] or [""]
        if tail[0] != last:
            last = tail[0]
            print(f"  [{int(time.time() - t0)}s] {last[:150]}", flush=True)
        if st and st != "running":
            break
    c = {}
    for _ in range(60):  # 进程退出后还要入账、生成结论：等结论真正就绪
        c = (http("GET", f"/api/runs/{rid}/conclusion").get("conclusion") or {})
        if c.get("verdict") and c.get("verdict") != "pending":
            break
        time.sleep(2)
    v = c.get("verdict")
    head = (c.get("headline") or {}).get("zh", "")
    trust = (c.get("trust") or {}).get("label", "")
    print(f"  结果：{st} · 判定 {v} · 可信度 {trust}\n  {head}", flush=True)
    if st != "success" or v not in expect:
        reasons = [k for k in (c.get("trust") or {}).get("checks", []) if k.get("status") == "fail"]
        for k in reasons:
            print(f"    ✗ {k.get('label')}：{k.get('detail')}")
        die(f"{label} 未通过（状态 {st}，判定 {v}）。日志：{API}/#/run/{rid}")
    return rid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="v9")
    ap.add_argument("--gate", default="v6")
    ap.add_argument("--project", default="p-4b7204")
    ap.add_argument("--skip-verify", action="store_true")
    ap.add_argument("--from", dest="start", type=int, default=0, help="从第几步开始（0-7），用于失败后续跑")
    a = ap.parse_args()
    S = a.start

    say("0/7 提交代码（有改动才提交）")
    if S <= 0 and sh(["git", "status", "--porcelain"], cwd=ROOT, check=False).stdout.strip():
        sh(["git", "add", "-A"], cwd=ROOT)
        sh(["git", "commit", "-m", "fix: 两轮检查修复（needs 强制、dbt 零断言、湖仓持久化与实体核对等）"], cwd=ROOT, check=False)

    if S <= 1:
      say("1/7 用新配置重建湖仓栈（首次可能要几分钟）")
      sh("docker info >/dev/null", check=True)
      restart_lake()
      p = sh(["docker", "exec", "iceberg-rest", "ls", "/catalog"], check=False)
      if "iceberg_catalog.db" not in p.stdout:
          sh(["docker", "logs", "--tail", "30", "iceberg-rest"], check=False)
          die("Iceberg 目录没有落到持久化卷（/catalog 下没有 iceberg_catalog.db）")
      print("  ✓ Iceberg 目录已持久化到卷", flush=True)

    say("2/7 重启控制台服务（加载最新代码）")
    sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
    log = open(os.path.join(ROOT, "data", "server.log"), "a")
    subprocess.Popen(["node", "server.js"], cwd=ROOT, env=ENV, stdout=log, stderr=log, start_new_session=True)
    wait_url(API + "/api/config", 60, "控制台服务")
    print(f"  ✓ 控制台已启动：{API}（日志 data/server.log）", flush=True)
    time.sleep(4)  # 等启动后的湖仓盘点

    if S <= 3: run_job("lakehouse.ingest", a.project, {"dataset": a.dataset}, f"3/7 数据集入湖 {a.dataset}")
    if S <= 4: run_job("lakehouse.loop", a.project, {"gate": a.gate}, f"4/7 闭环产物入湖（门禁 {a.gate}）")
    if S <= 5: run_job("quality.dbt", a.project, {}, "5/7 dbt 质量门禁")
    if S <= 6: run_job("lakehouse.read", a.project, {"dataset": a.dataset}, f"6/7 湖仓导出 {a.dataset}")

    if a.skip_verify:
        say("完成（跳过了持久化验证）")
        return
    say("7/7 再重启一次湖仓栈，验证数据不会丢")
    restart_lake()
    q = http("POST", "/api/query", {"sql": "SELECT dataset_node, dataset_version, count(*) FROM iceberg.raw.dataset_images GROUP BY 1, 2"}, timeout=90)
    rows = q.get("rows") or []
    print(f"  湖内数据：{rows}", flush=True)
    if not any(str(r[1]) == a.dataset.lstrip("v") for r in rows):
        die("重启后湖里查不到刚入湖的版本——持久化没生效")
    say("全部完成 ✓ 重新入湖成功，重启后数据仍在。下次训练在「配置」里选「湖仓导出数据集」最新版即可。")


if __name__ == "__main__":
    main()
