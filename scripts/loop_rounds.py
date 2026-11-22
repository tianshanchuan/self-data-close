#!/usr/bin/env python3
"""轮次看板：把「数据集版本 / 训练 / 评测 / 切片 / 门禁」汇总成一轮记录并追加到 rounds.json。

每轮记录：轮次号、时间、数据集规模与切分、训练配置与 mAP、评测 Δ 与 CI、目标切片 Δ 与 CI、
门禁结论。用于 B5/D3 的「目标切片 mAP / 整体 mAP」曲线。
"""
import argparse
import json
import os
import time

from _common import write_json_atomic


def load(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--artifacts", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--history", default="", help="上一版 rounds.json（追加一轮）")
    args = ap.parse_args()

    art = args.artifacts
    build = load(os.path.join(art, "coco_dataset", "build_report.json")) or {}
    train = load(os.path.join(art, "yolo_out", "train_report.json")) or {}
    metrics = load(os.path.join(art, "eval", "coco_metrics.json")) or {}
    slices = load(os.path.join(art, "eval", "slices.json")) or {}
    gate = load(os.path.join(art, "eval", "regression.json")) or {}

    rows = (slices.get("slices") or [])
    target = None
    req = load(os.path.join(art, "loop", "requirement.json")) or {}
    req_target = req.get("target_slice")
    if req_target:
        target = next((r for r in rows if r.get("slice") == req_target), None)
    if target is None and rows:
        cand = [r for r in rows if r.get("slice") != "all" and r.get("delta") is not None and not r.get("insufficient")]
        cand.sort(key=lambda r: r["delta"])
        target = cand[0] if cand else None

    round_rec = {
        "round": 0,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": {
            "images": build.get("images"),
            "train": (build.get("train") or {}).get("images"),
            "val": (build.get("val") or {}).get("images"),
            "test": (build.get("test") or {}).get("images"),
            "test_ids_hash": build.get("test_ids_hash"),
            "mode": build.get("mode", "build"),
            "added": build.get("added", 0),
        },
        "train": {
            "epochs": train.get("epochs_requested", train.get("epochs")),
            "epochs_ran": train.get("epochs_ran"),
            "best_epoch": train.get("best_epoch"),
            "early_stopped": train.get("early_stopped"),
            "patience": train.get("patience"),
            "lr0": train.get("lr0"),
            "imgsz": train.get("imgsz"),
            "freeze": train.get("freeze"),
            "mAP50_val": (train.get("metrics") or {}).get("mAP50"),
            "val_source": train.get("val_source"),
        },
        "eval": {
            "mAP50_ft": next((r.get("mAP50") for r in metrics.get("results", []) if r.get("label") == "fine_tuned"), None),
            "mAP50_pt": next((r.get("mAP50") for r in metrics.get("results", []) if r.get("label") == "pretrained"), None),
            "delta": (metrics.get("delta") or {}).get("mAP50"),
            "delta_ci": ((metrics.get("delta_ci") or {}).get("mAP50") or {}).get("delta"),
        },
        "target_slice": {
            "slice": target and target.get("slice"),
            "delta": target and target.get("delta"),
            "delta_ci": target and target.get("delta_ci"),
        },
        "gate": {"passed": gate.get("passed"), "status": gate.get("status", ""), "target_slice": gate.get("target_slice")},
    }

    history = []
    if args.history and os.path.isfile(args.history):
        try:
            history = json.load(open(args.history, encoding="utf-8")).get("rounds", [])
        except (OSError, ValueError):
            history = []
    round_rec["round"] = (history[-1]["round"] + 1) if history else 1
    history.append(round_rec)
    out = {
        "task": "闭环轮次看板",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "rounds": history,
        "headline": f"第 {round_rec['round']} 轮：整体 Δ={round_rec['eval']['delta']}，目标切片 {round_rec['target_slice']['slice']} Δ={round_rec['target_slice']['delta']}，门禁 {round_rec['gate']['status'] or '—'}",
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_json_atomic(args.out, out)
    print(out["headline"])
    print(f"写入 {args.out}（{len(history)} 轮）")


if __name__ == "__main__":
    main()
