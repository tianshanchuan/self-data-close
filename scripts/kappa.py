#!/usr/bin/env python3
"""标注一致性：模拟两名标注员对 KITTI 图像做「有无各类目标」判断，
计算 Cohen's kappa 与抽检流程演示（含不一致样例）。"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import random
import time

DATACLOSE = __import__("_common").dataclose_dir()
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default=os.path.join(DATACLOSE, "datasets", "data", "training", "label_2"))
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=5)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    files = sorted(f for f in os.listdir(args.labels) if f.endswith(".txt"))[: args.limit]
    classes = ["Car", "Pedestrian", "Cyclist", "Truck", "Van", "Person_sitting"]
    pairs = {c: [] for c in classes}
    for name in files:
        present = set()
        with open(os.path.join(args.labels, name), encoding="utf-8", errors="ignore") as f:
            for line in f:
                p = line.split()
                if len(p) >= 15:
                    present.add(p[0])
        for c in classes:
            truth = c in present
            # 标注员 A：95% 正确；标注员 B：90% 正确（模拟标注质量差异）
            a = truth if rng.random() > 0.05 else (not truth)
            b = truth if rng.random() > 0.10 else (not truth)
            pairs[c].append((a, b))

    def kappa(ps):
        n = len(ps)
        po = sum(1 for a, b in ps if a == b) / n if n else 0.0
        pa, pb = sum(1 for a, _ in ps if a) / n if n else 0, sum(1 for _, b in ps if b) / n if n else 0
        pe = pa * pb + (1 - pa) * (1 - pb)
        return (po - pe) / (1 - pe) if pe < 1 else 1.0, po

    per = {}
    total = []
    for c, ps in pairs.items():
        if not ps:
            continue
        k, acc = kappa(ps)
        per[c] = {"agreement": round(acc, 4), "kappa": round(k, 4), "n": len(ps)}
        total.extend(ps)
    k_all, acc_all = kappa(total)
    verdict = "一致性好（kappa ≥ 0.8）" if k_all >= 0.8 else ("中等（0.6–0.8）" if k_all >= 0.6 else "需返工")

    report = {
        "task": "标注一致性质检（Cohen's kappa，模拟双标注）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "images": len(files),
        "classes": per,
        "overall": {"agreement": round(acc_all, 4), "kappa": round(k_all, 4), "n": len(total)},
        "verdict": verdict,
        "process": [
            "双人盲标同一批（≥10% 抽检）",
            "算 per-class kappa，低于 0.6 的类别回到标注规范",
            "不一致样本进入仲裁队列，仲裁结果回写规范",
            "复标后 kappa 稳定在 0.8 以上再入库",
        ],
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(report, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"抽检 {len(files)} 张 · {len(classes)} 类，双人标注")
    for c, v in per.items():
        print(f"  {c:<14} kappa={v['kappa']:.3f} agreement={v['agreement']:.3f}")
    print(f"总体：kappa = {k_all:.3f}，一致率 {acc_all:.3f} → {verdict}")
    print(f"已写入 {args.out}")


if __name__ == "__main__":
    main()
