#!/usr/bin/env python3
"""评测指标：用 KITTI 2D 真值 + 扰动生成的模拟预测，手算 IoU / AP / mAP。
输出 metrics.json 与 metrics_report.md（mAP@0.5、mAP@0.5:0.95、逐类 AP、mean IoU）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import random
import time

DATACLOSE = __import__("_common").dataclose_dir()
IOU_THRESHOLDS = [round(0.5 + 0.05 * i, 2) for i in range(10)]  # 0.5 .. 0.95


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
            cls = parts[0]
            x1, y1, x2, y2 = map(float, parts[4:8])
            boxes.append({"cls": cls, "box": [x1, y1, x2, y2]})
    return boxes


def make_predictions(gt_boxes, rng):
    """模拟一个中等水平的检测器：真值附近扰动 + 少量误检。"""
    preds = []
    for b in gt_boxes:
        x1, y1, x2, y2 = b["box"]
        w, h = x2 - x1, y2 - y1
        j = lambda: rng.gauss(0, 0.10)
        conf = rng.uniform(0.35, 0.95)
        preds.append(
            {
                "cls": b["cls"],
                "conf": round(conf, 3),
                "box": [x1 + j() * w, y1 + j() * h, x2 + j() * w, y2 + j() * h],
            }
        )
    for _ in range(rng.randint(1, 3)):
        x1 = rng.uniform(0, 1100)
        y1 = rng.uniform(0, 250)
        preds.append(
            {
                "cls": rng.choice([b["cls"] for b in gt_boxes]) if gt_boxes else "Car",
                "conf": round(rng.uniform(0.1, 0.7), 3),
                "box": [x1, y1, x1 + rng.uniform(30, 200), y1 + rng.uniform(30, 200)],
            }
        )
    return preds


def average_precision(preds, gts, cls, thr):
    """all-point 插值的 AP。preds/gts 为该类别的预测与真值。"""
    preds = sorted([p for p in preds if p["cls"] == cls], key=lambda x: -x["conf"])
    gts = [g for g in gts if g["cls"] == cls]
    if not preds or not gts:
        return None, 0, 0
    used = [False] * len(gts)
    tp, fp = [], 0
    for p in preds:
        best_iou, best_j = 0.0, -1
        for j, g in enumerate(gts):
            if used[j]:
                continue
            v = iou(p["box"], g["box"])
            if v > best_iou:
                best_iou, best_j = v, j
        if best_iou >= thr and best_j >= 0:
            used[best_j] = True
            tp.append(1)
        else:
            fp += 1
            tp.append(0)
    cum_tp, cum_fp = 0, 0
    precisions, recalls = [], []
    npos = len(gts)
    for t in tp:
        cum_tp += t
        cum_fp += 0 if t else 1
        precisions.append(cum_tp / max(1, cum_tp + cum_fp))
        recalls.append(cum_tp / npos)
    ap = 0.0
    prev_r = 0.0
    for prec, rec in zip(precisions, recalls):
        ap += prec * (rec - prev_r)
        prev_r = rec
    # 最佳 F1 下的 P/R
    best_f1, best_p, best_r = -1, 0, 0
    for prec, rec in zip(precisions, recalls):
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0
        if f1 > best_f1:
            best_f1, best_p, best_r = f1, prec, rec
    return ap, best_p, best_r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default=os.path.join(DATACLOSE, "datasets", "data", "training", "label_2"))
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    t0 = time.time()
    files = sorted(f for f in os.listdir(args.labels) if f.endswith(".txt"))[: args.limit]
    images = []
    for name in files:
        gts = parse_kitti(os.path.join(args.labels, name))
        if not gts:
            continue
        preds = make_predictions(gts, rng)
        images.append({"image": name, "gts": gts, "preds": preds})
    print(f"评测集：KITTI 真值 {len(images)} 张，真值框 {sum(len(i['gts']) for i in images)} 个")
    print(f"模拟预测：{sum(len(i['preds']) for i in images)} 个（真值扰动 + 少量误检，seed={args.seed}）")

    classes = sorted({b["cls"] for i in images for b in i["gts"]})
    count = {c: 0 for c in classes}
    for i in images:
        for g in i["gts"]:
            count[g["cls"]] += 1
    classes = [c for c in classes if count[c] >= 5]

    def evaluate(thr):
        rows = []
        for cls in classes:
            aps_ = []
            ps_, rs_ = [], []
            for i in images:
                a, p, r = average_precision(i["preds"], i["gts"], cls, thr)
                if a is not None:
                    aps_.append(a)
                    ps_.append(p)
                    rs_.append(r)
            if aps_:
                rows.append({"cls": cls, "ap": sum(aps_) / len(aps_), "n": len(aps_)})
        return rows

    rows50 = evaluate(0.5)
    rows5095 = evaluate(0.5)  # 占位，下面按多阈值平均
    per_class = {}
    for t in IOU_THRESHOLDS:
        rows = evaluate(t)
        for r in rows:
            per_class.setdefault(r["cls"], {"ap50": 0.0, "ap5095": 0.0, "gt": 0})
            if t == 0.5:
                per_class[r["cls"]]["ap50"] = r["ap"]
            per_class[r["cls"]]["ap5095"] += r["ap"] / len(IOU_THRESHOLDS)
            per_class[r["cls"]]["gt"] = count[r["cls"]]

    map50 = sum(v["ap50"] for v in per_class.values()) / len(per_class) if per_class else 0.0
    map5095 = sum(v["ap5095"] for v in per_class.values()) / len(per_class) if per_class else 0.0

    # mean IoU：0.5 阈值下匹配对
    ious = []
    for i in images:
        for p in i["preds"]:
            best, bj = 0.0, -1
            for j, g in enumerate(i["gts"]):
                v = iou(p["box"], g["box"])
                if g["cls"] == p["cls"] and v > best:
                    best, bj = v, j
            if best >= 0.5 and bj >= 0:
                ious.append(best)
    mean_iou = sum(ious) / len(ious) if ious else 0.0

    elapsed = int((time.time() - t0) * 1000)
    report = {
        "task": "KITTI 2D 检测 · 手算 IoU/AP/mAP（模拟预测）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "params": {"images": len(images), "seed": args.seed, "iouThresholds": IOU_THRESHOLDS, "classes": classes},
        "summary": {
            "mAP@0.5": round(map50, 4),
            "mAP@0.5:0.95": round(map5095, 4),
            "meanIoU": round(mean_iou, 4),
            "elapsedMs": elapsed,
        },
        "classes": [
            {
                "name": c,
                "gt": per_class[c]["gt"],
                "ap50": round(per_class[c]["ap50"], 4),
                "ap5095": round(per_class[c]["ap5095"], 4),
            }
            for c in classes
            if c in per_class
        ],
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"mAP@0.5 = {report['summary']['mAP@0.5']:.4f}  mAP@0.5:0.95 = {report['summary']['mAP@0.5:0.95']:.4f}  meanIoU = {mean_iou:.4f}")
    for c in report["classes"]:
        print(f"  {c['name']:<12} GT {c['gt']:>4}  AP@0.5 {c['ap50']:.4f}  AP@0.5:0.95 {c['ap5095']:.4f}")
    print(f"已写入 {args.out}（{elapsed}ms）")

    md = os.path.join(os.path.dirname(os.path.abspath(args.out)), "METRICS_REPORT.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write("# 评测指标报告\n\n")
        f.write(f"- 任务：{report['task']}\n- 生成时间：{report['generatedAt']}\n")
        f.write(f"- 样本：KITTI 真值 {len(images)} 张 / 模拟预测\n\n## 汇总\n\n")
        for k, v in report["summary"].items():
            f.write(f"- {k}：{v}\n")
        f.write("\n## 逐类\n\n| 类别 | GT | AP@0.5 | AP@0.5:0.95 |\n|---|---|---|---|\n")
        for c in report["classes"]:
            f.write(f"| {c['name']} | {c['gt']} | {c['ap50']} | {c['ap5095']} |\n")
    print(f"已写入 {md}")


if __name__ == "__main__":
    main()
