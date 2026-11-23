#!/usr/bin/env python3
"""对照实验：同一模型、同一评测器，在「含重复的脏数据集」与「去重后数据集」上对比指标，
并给出 bootstrap 95% 置信区间与污染（重复/近重复）检查。
数据：KITTI 2D 真值 + 模拟预测（固定 seed，两个数据集上同一图像的预测完全一致）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import random
import time

DATACLOSE = __import__("_common").dataclose_dir()
def iou(a, b):
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def parse_kitti(path):
    boxes = []
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 15:
                continue
            boxes.append({"cls": parts[0], "box": list(map(float, parts[4:8]))})
    return boxes


def preds_for(name, gts, seed=7):
    """按图像名做确定性模拟预测（两个数据集共用同一预测，保证「模型没变」）。"""
    rng = random.Random(f"{seed}:{name}")
    preds = []
    for b in gts:
        x1, y1, x2, y2 = b["box"]
        w, h = x2 - x1, y2 - y1
        j = lambda: rng.gauss(0, 0.10)
        preds.append({"cls": b["cls"], "conf": round(rng.uniform(0.35, 0.95), 3),
                      "box": [x1 + j() * w, y1 + j() * h, x2 + j() * w, y2 + j() * h]})
    for _ in range(rng.randint(1, 3)):
        x1, y1 = rng.uniform(0, 1100), rng.uniform(0, 250)
        preds.append({"cls": rng.choice([b["cls"] for b in gts]) if gts else "Car",
                      "conf": round(rng.uniform(0.1, 0.7), 3),
                      "box": [x1, y1, x1 + rng.uniform(30, 200), y1 + rng.uniform(30, 200)]})
    return preds


def average_precision(preds, gts, cls, thr):
    preds = sorted([p for p in preds if p["cls"] == cls], key=lambda x: -x["conf"])
    gts = [g for g in gts if g["cls"] == cls]
    if not preds or not gts:
        return None
    used = [False] * len(gts)
    tp, cum_tp, cum_fp = [], 0, 0
    for p in preds:
        best, bj = 0.0, -1
        for j, g in enumerate(gts):
            if used[j]:
                continue
            v = iou(p["box"], g["box"])
            if v > best:
                best, bj = v, j
        if best >= thr and bj >= 0:
            used[bj] = True
            tp.append(1)
        else:
            tp.append(0)
    prec, rec, npos = [], [], len(gts)
    ap = 0.0
    prev_r = 0.0
    for t in tp:
        cum_tp += t
        cum_fp += 0 if t else 1
        p_ = cum_tp / max(1, cum_tp + cum_fp)
        r_ = cum_tp / npos
        ap += p_ * (r_ - prev_r)
        prev_r = r_
    return ap


def map50(images, classes):
    """images: list of {gts, preds}；返回 mAP@0.5。"""
    aps = []
    for cls in classes:
        vals = []
        for img in images:
            a = average_precision(img["preds"], img["gts"], cls, 0.5)
            if a is not None:
                vals.append(a)
        if vals:
            aps.append(sum(vals) / len(vals))
    return sum(aps) / len(aps) if aps else 0.0


def near_dup(a, b, k=5):
    """字符 5-gram Jaccard，近似重复检测（演示用）。"""
    sa = {a[i:i + k] for i in range(max(0, len(a) - k + 1))}
    sb = {b[i:i + k] for i in range(max(0, len(b) - k + 1))}
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default=os.path.join(DATACLOSE, "datasets", "data", "training", "label_2"))
    ap.add_argument("--limit", type=int, default=150)
    ap.add_argument("--dup", type=int, default=40)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    t0 = time.time()
    files = sorted(f for f in os.listdir(args.labels) if f.endswith(".txt"))[: args.limit]
    items = []
    for name in files:
        gts = parse_kitti(os.path.join(args.labels, name))
        if not gts:
            continue
        items.append({"name": name, "gts": gts})

    # 两个数据集：A 含重复（dup 张被复制一遍），B 去重
    dup_names = [it["name"] for it in items[: args.dup]]
    images_a = items + [it for it in items[: args.dup]]
    images_b = items
    for it in items:
        it["preds"] = preds_for(it["name"], it["gts"])
    classes = [c for c in {b["cls"] for it in items for b in it["gts"]}
               if sum(1 for it in items for b in it["gts"] if b["cls"] == c) >= 5]

    def build(list_items):
        # 重复项共享同一 preds（同一模型输出）
        return [{"gts": it["gts"], "preds": it["preds"]} for it in list_items]

    m_a = map50(build(images_a), classes)
    m_b = map50(build(images_b), classes)

    # 配对 bootstrap：对唯一图像重采样，保持重复结构
    rng = random.Random(42)
    deltas = []
    dup_set = set(dup_names)
    idx = list(range(len(items)))
    for _ in range(400):
        sample = [items[rng.choice(idx)] for _ in idx]
        a = [{"gts": it["gts"], "preds": it["preds"]} for it in sample]
        a += [{"gts": it["gts"], "preds": it["preds"]} for it in sample if it["name"] in dup_set]
        b = [{"gts": it["gts"], "preds": it["preds"]} for it in sample]
        deltas.append(map50(b, classes) - map50(a, classes))
    deltas.sort()
    lo, hi = deltas[int(0.025 * len(deltas))], deltas[int(0.975 * len(deltas)) - 1]

    # 污染检查：A 中的重复率 + 近重复示例
    dup_rate = len(images_a) - len({it["name"] for it in images_a})
    dup_rate = dup_rate / max(1, len(images_a))
    # 用一个近似重复检查示意：比较 eval 集 A 中每张图标签串的重复
    label_counts = {}
    for it in images_a:
        key = tuple(sorted(b["cls"] for b in it["gts"]))
        label_counts[key] = label_counts.get(key, 0) + 1
    max_group = max(label_counts.values()) if label_counts else 0

    delta = m_b - m_a
    sig = "显著" if (lo > 0 or hi < 0) else "不显著"
    report = {
        "task": "对照实验：含重复数据集 vs 去重后数据集（同一模型、同一评测器）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "params": {"images": len(items), "dupImages": args.dup, "bootstrap": 400, "classes": classes},
        "datasets": {
            "A_含重复": {"images": len(images_a), "mAP@0.5": round(m_a, 4)},
            "B_去重后": {"images": len(images_b), "mAP@0.5": round(m_b, 4)},
        },
        "delta": round(delta, 4),
        "ci95": [round(lo, 4), round(hi, 4)],
        "significance": sig,
        "contamination": {
            "duplicateImages": len(images_a) - len({it["name"] for it in images_a}),
            "duplicateRate": round(dup_rate, 4),
            "largestLabelGroup": max_group,
        },
        "verdict": (
            "去重后指标变化在 95% 置信区间内"
            + ("显著" if sig == "显著" else "不显著")
            + "；含重复数据集会污染评测分布，结论需谨慎"
        ),
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"数据集 A（含 {report['contamination']['duplicateImages']} 张重复）：{len(images_a)} 张，mAP@0.5 = {m_a:.4f}")
    print(f"数据集 B（去重后）：{len(images_b)} 张，mAP@0.5 = {m_b:.4f}")
    print(f"差值 Δ = {delta:+.4f}，bootstrap 95% CI = [{lo:+.4f}, {hi:+.4f}] → {sig}")
    print(f"污染检查：重复率 {dup_rate:.1%}，最大标签组 {max_group} 张")
    print(f"已写入 {args.out}（{report['elapsedMs']}ms）")

    md = os.path.join(os.path.dirname(os.path.abspath(args.out)), "COMPARE_REPORT.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write("# 数据改动 → 评测变化 对照实验\n\n")
        f.write(f"- 任务：{report['task']}\n- 生成时间：{report['generatedAt']}\n")
        f.write(f"- 样本：{len(items)} 张唯一图像，其中 {args.dup} 张被复制进 A 组\n\n")
        f.write("## 结果\n\n| 数据集 | 图像数 | mAP@0.5 |\n|---|---|---|\n")
        for k, v in report["datasets"].items():
            f.write(f"| {k} | {v['images']} | {v['mAP@0.5']} |\n")
        f.write(f"\n- 差值 Δ = {delta:+.4f}\n- bootstrap 95% 置信区间：[{lo:+.4f}, {hi:+.4f}]\n")
        f.write(f"- 结论：{sig}（区间跨 0 则不显著）\n\n")
        f.write("## 污染检查\n\n")
        f.write(f"- 重复图像：{report['contamination']['duplicateImages']} 张（{dup_rate:.1%}）\n")
        f.write(f"- 最大标签组：{max_group} 张\n\n")
        f.write(f"> {report['verdict']}\n")
    print(f"已写入 {md}")


if __name__ == "__main__":
    main()
