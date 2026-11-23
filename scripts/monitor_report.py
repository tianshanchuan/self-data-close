#!/usr/bin/env python3
"""回流监控报告（按项目）：九站最近一次成功运行、结论判定与可信度、闭环缺口，写 JSON 报告并保留历史副本。

口径（修复 B7）：
- 只统计当前项目（SDC_PROJECT / projectId 环境变量）的运行，不再混入其他项目；
- 每站看「最近一次成功运行」的结论判定（verdict）与可信度（trust），而不是只看有没有成功记录；
- 闭环缺口按主线链路检查：入湖→dbt→导出→训练→评测→门禁→发布→marts。
"""
import json
import os
import shutil
from datetime import datetime

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(PROJ, "data")
STATE = os.path.join(DATA, "state.json")
PROJECT = os.environ.get("projectId") or os.environ.get("SDC_PROJECT") or "default"
ART = os.environ.get("SDC_ARTIFACTS") or os.path.join(DATA, "artifacts")

STAGES = [
    ("collect", "采集与摄取"), ("storage", "存储与湖仓"), ("quality", "挖掘筛选"), ("clean", "清洗与标注"),
    ("dataset", "训练集构建"), ("train", "训练"), ("eval", "评测"), ("sim", "仿真"), ("loop", "监控回流"),
]
MAINLINE = [
    ("dataset.coco", "建集"), ("lakehouse.ingest", "入湖"), ("quality.dbt", "dbt 门禁"), ("lakehouse.read", "湖仓导出"),
    ("train.yolo-ft", "训练"), ("eval.coco-map", "评测"), ("eval.slices", "切片"), ("eval.regression", "发布门禁"),
    ("release.promote", "冠军发布"), ("loop.rounds", "轮次"), ("lakehouse.loop", "闭环入湖"),
]


def main():
    runs = []
    db = os.path.join(DATA, "state.db")
    if os.path.isfile(db):  # SQLite 是主存储（state.json 只是每分钟的快照）
        import sqlite3

        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        runs = [json.loads(r[0]) for r in con.execute("SELECT doc FROM runs ORDER BY seq")]
        con.close()
    if not runs:
        try:
            runs = json.load(open(STATE, encoding="utf-8")).get("runs", [])
        except (OSError, ValueError):
            pass
    mine = [r for r in runs if (r.get("projectId") or "default") == PROJECT and r.get("jobId") != "loop.report"]

    def brief(r):
        if not r:
            return None
        c = r.get("conclusion") or {}
        return {"runId": r.get("runId"), "jobId": r.get("jobId"), "endedAt": r.get("endedAt"),
                "verdict": c.get("verdict"), "trust": (c.get("trust") or {}).get("level")}

    def last_ok(pred):
        for r in reversed(mine):
            if r.get("status") == "success" and pred(r):
                return r
        return None

    report = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "project": PROJECT,
        "runs": {"total": len(mine), "success": sum(1 for r in mine if r.get("status") == "success"),
                 "failed": sum(1 for r in mine if r.get("status") == "error")},
        "stages": [], "mainline": [], "gaps": [],
    }
    print(f"回流监控报告 · 项目 {PROJECT} · {report['generatedAt']}")
    print(f"运行 {report['runs']['total']}（成功 {report['runs']['success']} / 失败 {report['runs']['failed']}）\n")
    for sid, name in STAGES:
        r = last_ok(lambda x, s=sid: x.get("stage") == s)
        b = brief(r)
        ok = bool(b) and b["verdict"] not in (None, "done", "fail")
        report["stages"].append({"stage": sid, "name": name, "ok": ok, "last": b})
        print(f"{name:<8}{'就绪' if ok else '缺口':<4} {(b or {}).get('jobId') or '—'} verdict={(b or {}).get('verdict')} trust={(b or {}).get('trust')}")
        if not ok:
            report["gaps"].append({"stage": sid, "name": name, "basis": "没有带数据结论的成功运行" if not b else f"最近结论为 {b['verdict']}"})
    print("\n主线闭环：")
    for jid, label in MAINLINE:
        b = brief(last_ok(lambda x, j=jid: x.get("jobId") == j))
        st = "缺失" if not b else ("可信" if b["trust"] == "trusted" else f"{b['verdict']}/{b['trust']}")
        report["mainline"].append({"jobId": jid, "label": label, "last": b, "status": st})
        print(f"  {label:<8}{st}")
        if not b:
            report["gaps"].append({"stage": jid, "name": label, "basis": "主线环节从未成功运行"})
    failed = [brief(r) for r in mine if r.get("status") == "error"][-5:]
    report["recentFailures"] = failed
    os.makedirs(ART, exist_ok=True)
    out = os.path.join(ART, "monitor-report.json")
    hist = os.path.join(ART, "monitor-history")
    os.makedirs(hist, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    shutil.copyfile(out, os.path.join(hist, f"report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"))
    print(f"\n缺口 {len(report['gaps'])} 项 · 报告 {out}")


if __name__ == "__main__":
    main()
