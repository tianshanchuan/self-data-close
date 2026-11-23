#!/usr/bin/env python3
"""第二批改动的一键执行：
1 重启控制台（加载 .env / SQLite / 评测站 / 回流与标注 / 编排）
2 定向扩展集、随机对照集入湖 → dbt → 两个扩展集都从湖仓导出
3 同步主线到 DolphinScheduler（调度器没启动会先启动它）
4（可选 --round）跑一整轮闭环：用湖仓导出的定向扩展集训练 → 评测 → 切片/域偏移 → 台账 → 需求单 → 门禁；
   门禁通过就晋升冠军；最后闭环产物入湖 + dbt。门禁不通过时照常记账，不会强行发布。
用法：python3 scripts/r2_run.py [--round] [--project p-4b7204] [--from N]
"""
import argparse
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reingest as base  # noqa: E402  复用 HTTP / 等待 / 作业运行工具

ROOT, WORK, API = base.ROOT, base.WORK, base.API


def restart_console():
    base.say("1 重启控制台（加载最新代码与 .env）")
    base.sh("lsof -ti tcp:8400 | xargs kill 2>/dev/null; sleep 2", check=False)
    log = open(os.path.join(ROOT, "data", "server.log"), "a")
    subprocess.Popen(["node", "server.js"], cwd=ROOT, env=base.ENV, stdout=log, stderr=log, start_new_session=True)
    base.wait_url(API + "/api/config", 60, "控制台服务")
    cfg = base.http("GET", "/api/config")
    st = cfg.get("store") or {}
    print(f"  ✓ 控制台已启动 · 运行记录存储：{st.get('mode')} {st.get('note') or ''}", flush=True)
    time.sleep(4)


def ds_up():
    try:
        import urllib.request

        urllib.request.urlopen(os.environ.get("DS_API", "http://127.0.0.1:12345") + "/dolphinscheduler/ui/", timeout=5)
        return True
    except Exception:  # noqa: BLE001
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default="p-4b7204")
    ap.add_argument("--round", action="store_true", help="同时跑一整轮闭环（训练约 10–30 分钟）")
    ap.add_argument("--from", dest="start", type=int, default=1)
    a = ap.parse_args()
    P, S = a.project, a.start
    if S <= 1:
        restart_console()
    else:
        base.wait_url(API + "/api/config", 30, "控制台服务")
    if S <= 2:
        base.run_job("lakehouse.ingest", P, {"ext": "latest"}, "2a 定向扩展集入湖")
        base.run_job("lakehouse.ingest", P, {"extrand": "latest"}, "2b 随机对照集入湖")
        base.run_job("quality.dbt", P, {"ext": "latest"}, "2c dbt 质量门禁（定向扩展集）")
        base.run_job("quality.dbt", P, {"extrand": "latest"}, "2c' dbt 质量门禁（随机对照集）")
        base.run_job("lakehouse.read", P, {"extrand": "latest"}, "2d 随机对照集湖仓导出")
        base.run_job("lakehouse.read", P, {"ext": "latest"}, "2e 定向扩展集湖仓导出")
    if S <= 3:
        base.say("3 同步主线到 DolphinScheduler")
        if not ds_up():
            base.sh("./start.sh scheduler", cwd=WORK, check=False)
            for _ in range(60):
                if ds_up():
                    break
                time.sleep(5)
        if ds_up():
            try:
                base.run_job("orchestrate.ds-sync", P, {}, "3 同步工作流")
            except SystemExit:
                print("  ⚠ 工作流同步失败（不影响入湖结果），把上面的输出发给 AWS Quick 排查；继续后面的步骤", flush=True)
        else:
            print("  ⚠ DolphinScheduler 没有起来，跳过同步（稍后在控制台运行「同步主线到 DolphinScheduler」即可）", flush=True)
    if not a.round:
        base.say("完成 ✓ 扩展集已入湖并通过 dbt；如需跑一整轮闭环（含冠军发布判定），加 --round 再运行：python3 scripts/r2_run.py --round --from 4")
        return
    if S <= 4:
        base.run_job("train.yolo-ft", P, {"lakehouse": "latest"}, "4a 训练（湖仓导出的定向扩展集）")
        base.run_job("eval.coco-map", P, {"lakehouse": "latest"}, "4b COCO 评测（挑战者 vs 冠军/预训练）", expect=("pass", "warn", "fail"))
        base.run_job("eval.slices", P, {}, "4c 切片评测", expect=("pass", "warn", "fail"))
        base.run_job("eval.shift", P, {}, "4d 域偏移评测", expect=("pass", "warn", "fail"))
        base.run_job("loop.badcase-ledger", P, {}, "4e 坏例台账", expect=("pass", "warn"))
        base.run_job("loop.requirement", P, {}, "4f 数据需求单", expect=("pass", "warn"))
    gate_pass = False
    if S <= 5:
        base.run_job("eval.regression", P, {}, "5 发布门禁", expect=("pass", "fail"))
        runs = base.http("GET", f"/api/runs?project={P}&limit=5").get("runs") or []
        g = next((r for r in runs if r.get("jobId") == "eval.regression"), {})
        gate_pass = ((g.get("conclusion") or {}).get("verdict") == "pass")
        base.run_job("loop.rounds", P, {}, "5b 轮次看板", expect=("pass", "warn"))
        if gate_pass:
            base.run_job("release.promote", P, {}, "5c 冠军发布")
        else:
            print("  门禁未通过：不发布冠军（这是正确行为）。下一轮按新需求单挖难例/补真实回流后再试。", flush=True)
    if S <= 6:
        base.run_job("lakehouse.loop", P, {}, "6a 闭环产物入湖", expect=("pass",))
        base.run_job("quality.dbt", P, {}, "6b dbt 质量门禁")
    base.say("全部完成 ✓" + (" 冠军已发布，下一轮评测将以它为基线。" if gate_pass else " 本轮门禁未通过，未发布冠军。"))


if __name__ == "__main__":
    main()
