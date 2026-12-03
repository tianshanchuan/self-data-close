#!/usr/bin/env python3
"""读 arith.train 的曲线，复算过拟合点/涌现点。图由结论层画，这里只落一份标记索引。"""
import argparse
import os

from _common import write_json_atomic
from arith_train import emerge_step, load_jsonl, overfit_step, verdict_of


def load_curve(path):
    return load_jsonl(path) if os.path.isfile(path) else []


def load_report(path):
    import json
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def resolve_train_dir(path):
    if os.path.isfile(path):
        path = os.path.dirname(path)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    src = resolve_train_dir(args.train)
    curve_path = os.path.join(src, "train_curve.jsonl")
    curve = load_curve(curve_path)
    if not curve:
        raise SystemExit(f"没有训练曲线：{curve_path}（先跑 arith.train）")
    report = load_report(os.path.join(src, "train_report.json"))
    last = curve[-1]
    view = {
        "verdict": verdict_of(curve),
        "emerged": emerge_step(curve) is not None,
        "emerge_step": emerge_step(curve),
        "overfit_step": overfit_step(curve),
        "points": len(curve),
        "final_step": last.get("step"),
        "final_train_acc": last.get("train_acc"),
        "final_val_acc": last.get("val_acc"),
        "final_train_loss": last.get("train_loss"),
        "final_val_loss": last.get("val_loss"),
        "op": report.get("op"),
        "digits": report.get("digits"),
        "n_params": report.get("n_params"),
        "weight_decay": report.get("weight_decay"),
        "lr": report.get("lr"),
        "steps": report.get("steps"),
        "device": report.get("device"),
        "rule": "与 arith.train 同一条规则：整条答案准确率首次>=0.9 且其后>=0.8；图用训练曲线原文，不在这里复制整条曲线",
    }
    os.makedirs(args.out, exist_ok=True)
    write_json_atomic(os.path.join(args.out, "curve_view.json"), view)
    print(f"判定 {view['verdict']}  过拟合点 {view['overfit_step']}  涌现点 {view['emerge_step']}  曲线 {view['points']} 点")
    print(f"已写入 {args.out}/curve_view.json")


if __name__ == "__main__":
    main()
