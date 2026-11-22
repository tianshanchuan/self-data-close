#!/usr/bin/env python3
"""回流监控报告：汇总八站状态、最近运行与产物缺口，写 JSON 报告并保留历史副本。"""
import json
import os
import shutil
from datetime import datetime

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATACLOSE = os.environ.get("DATACLOSE_DIR", "../../dataclose")
DATA = os.path.join(PROJ, "data")
ART = os.path.join(DATA, "artifacts")
STATE = os.path.join(DATA, "state.json")

STAGES = [
    ("collect", "采集与摄取"),
    ("storage", "存储与湖仓"),
    ("quality", "挖掘筛选"),
    ("clean", "清洗与标注"),
    ("dataset", "训练集构建"),
    ("train", "训练"),
    ("sim", "评测与仿真"),
    ("loop", "监控回流"),
]


def main():
    runs = []
    if os.path.isfile(STATE):
        try:
            runs = json.load(open(STATE, encoding="utf-8")).get("runs", [])
        except Exception:  # noqa: BLE001
            runs = []

    def last_ok(stage):
        for r in reversed(runs):
            if r.get("stage") == stage and r.get("status") == "success":
                return r
        return None

    def last_any(stage):
        for r in reversed(runs):
            if r.get("stage") == stage:
                return r
        return None

    def exists(rel):
        return os.path.exists(os.path.join(PROJ, rel))

    def sha_dir(rel):
        p = os.path.join(PROJ, rel)
        if not os.path.isdir(p):
            return 0
        return sum(len(fs) for _, _, fs in os.walk(p))

    checks = {
        "collect": (sha_dir("data/artifacts/frames") > 0 or os.path.isdir(os.path.join(DATACLOSE, "datasets", "data")),
                    "数据集与抽帧产物"),
        "storage": (last_ok("storage") is not None, "湖仓栈启动成功记录"),
        "quality": (last_ok("quality") is not None, "去重作业成功记录"),
        "clean": (last_ok("clean") is not None, "预标注/标注检查成功记录"),
        "dataset": (exists("data/artifacts/dataset/DATASET_CARD.md"), "数据集卡片"),
        "train": (last_ok("train") is not None, "评测作业成功记录"),
        "sim": (last_ok("sim") is not None, "仿真检查成功记录"),
        "loop": (True, "本报告"),
    }

    report = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "stages": [],
        "runs": {
            "total": len(runs),
            "success": sum(1 for r in runs if r.get("status") == "success"),
            "failed": sum(1 for r in runs if r.get("status") == "error"),
            "last": runs[-1] if runs else None,
        },
        "gaps": [],
    }

    print(f"回流监控报告  {report['generatedAt']}")
    print(f"作业总数 {report['runs']['total']}（成功 {report['runs']['success']} / 失败 {report['runs']['failed']}）")
    print()
    print(f"{'站点':<6}{'状态':<6}{'依据'}")
    for sid, name in STAGES:
        ok, why = checks[sid]
        mark = "就绪" if ok else "缺口"
        print(f"{sid:<8}{mark:<6}{why}")
        report["stages"].append({"stage": sid, "name": name, "ok": ok, "basis": why})
        if not ok:
            report["gaps"].append({"stage": sid, "name": name, "basis": why})

    failed = [r for r in runs if r.get("status") == "error"][-5:]
    if failed:
        print()
        print("最近失败作业：")
        for r in failed:
            print(f"  {r.get('jobTitle', r.get('jobId'))}  exit={r.get('exitCode')}  {r.get('startedAt')}")

    os.makedirs(ART, exist_ok=True)
    out = os.path.join(ART, "monitor-report.json")
    hist = os.path.join(ART, "monitor-history")
    os.makedirs(hist, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    shutil.copyfile(out, os.path.join(hist, f"report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"))
    print()
    print(f"报告已写入：{out}")
    print(f"历史副本：{hist}/")


if __name__ == "__main__":
    main()
