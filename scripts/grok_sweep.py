#!/usr/bin/env python3
"""对 train_frac 或 weight_decay 各跑一轮短训练，记下每组是否顿悟、顿悟发生在哪一步。"""
import argparse
import os

import torch

from _common import write_json_atomic
from grok_gen import build_table
from grok_train import fit, resolve_dataset

FRACTIONS = (0.3, 0.5, 0.7)  # 数据越少，论文里顿悟通常越晚
DECAYS = (0.0, 0.5, 1.0, 2.0)  # 权重衰减越强，顿悟通常越早；0 常常不发生


def log_every_for(steps):
    return max(1, min(100, steps // 20 or 1))  # 短跑也至少留下约 20 个点


def one_run(train_rows, val_rows, p, steps, weight_decay, lr, seed, train_frac, label):
    every = log_every_for(steps)
    print(f"\n==== {label}  steps={steps} log_every={every} ====", flush=True)
    curve, summary = fit(train_rows, val_rows, p, steps, weight_decay, lr, every, seed)
    summary.update({
        "label": label,
        "train_frac": train_frac,
        "grok_label": str(summary["grok_step"]) if summary["grok_step"] is not None else "未顿悟",
        "curve": curve,
    })
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()  # 下一组再占 MPS，避免四组权重叠在显存里
    return summary


def trend_note(dim, runs):
    steps = [r["grok_step"] for r in runs]
    if any(s is None for s in steps):
        missing = sum(s is None for s in steps)
        return f"{missing}/{len(runs)} 组未顿悟。有组没跃升时，不能比较「谁更早」。"
    if dim == "weight_decay":
        ordered = all(steps[i] >= steps[i + 1] for i in range(len(steps) - 1))
        return "权重衰减越大，顿悟步数越早（与论文方向一致）。" if ordered else "权重衰减与顿悟步数不是单调变早，这次扫描不能支持「衰减越强越早」。"
    ordered = all(steps[i] >= steps[i + 1] for i in range(len(steps) - 1))  # 0.3 → 0.7，数据变多应更早
    return "训练集越少，顿悟越晚（与论文方向一致）。" if ordered else "训练集比例与顿悟步数不是单调关系，这次扫描不能支持「数据越少越晚」。"


def sweep_verdict(runs):
    if any(r["grokked"] for r in runs):
        return "已顿悟"
    if any(r["overfit_step"] is not None for r in runs):
        return "尚未顿悟"
    return "训练不足"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sweep-dim", choices=["train_frac", "weight_decay"], default="weight_decay")
    ap.add_argument("--steps-per-run", type=int, default=5000)
    ap.add_argument("--lr", type=float, default=1e-3)
    args = ap.parse_args()
    if args.steps_per_run < 1:
        raise SystemExit("steps_per_run 至少为 1")
    train_rows, val_rows, report = resolve_dataset(args.dataset)
    p = int(report.get("p") or train_rows[0]["p"])
    op = report.get("op") or train_rows[0].get("op") or "add"
    seed = int(report.get("seed", 42))
    base_frac = report.get("train_frac")
    runs = []
    if args.sweep_dim == "train_frac":
        for frac in FRACTIONS:
            rows, tr, va = build_table(p, op, seed, frac)  # 同一张表、同一种子，只改变划分比例
            runs.append(one_run(tr, va, p, args.steps_per_run, 1.0, args.lr, seed, frac, f"frac={frac:g}"))
            del rows
    else:
        if base_frac is None:
            base_frac = round(len(train_rows) / (len(train_rows) + len(val_rows)), 4)
        for wd in DECAYS:
            runs.append(one_run(train_rows, val_rows, p, args.steps_per_run, wd, args.lr, seed, base_frac, f"wd={wd:g}"))
    out = {
        "sweep_dim": args.sweep_dim,
        "steps_per_run": args.steps_per_run,
        "lr": args.lr,
        "p": p,
        "op": op,
        "seed": seed,
        "base_train_frac": base_frac,
        "fixed_weight_decay": 1.0 if args.sweep_dim == "train_frac" else None,
        "grid": list(FRACTIONS if args.sweep_dim == "train_frac" else DECAYS),
        "verdict": sweep_verdict(runs),
        "trend": trend_note(args.sweep_dim, runs),
        "runs": runs,
    }
    os.makedirs(args.out, exist_ok=True)
    write_json_atomic(os.path.join(args.out, "sweep_report.json"), out)
    for r in runs:
        print(f"{r['label']}  {r['verdict']}  顿悟 {r['grok_label']}  最终 val_acc={r['final_val_acc']}")
    print(out["trend"])
    print(f"已写入 {args.out}/sweep_report.json")


if __name__ == "__main__":
    main()
