#!/usr/bin/env python3
"""切片评测 + 坏例落表：复用 eval.coco-map 的预测缓存，按切片算 mAP 与 Δ，输出 badcases.jsonl。

切片（全部来自 COCO 标注/图像，无需新标注）：
- small / medium / large（按 GT 面积）
- crowded（每图 GT 框 ≥15）
- low_light（图像 HSV V 通道均值 <70）
- kitchen / traffic（类别组）
每切片给出 n_img / n_gt / mAP50(ft) / mAP50(pt) / Δ / Δ 的 95% CI（bootstrap，小切片可关）。
"""
import argparse
import json
import os
import time

from _common import write_json_atomic, write_jsonl_atomic
from _coco_shared import bootstrap_ci, compute_slices, eval_slice, load_preds_cache, preds_cache_path


def iou_xyxy(a, b):
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    ua = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / ua if ua > 0 else 0.0


def xywh_to_xyxy(b):
    x, y, w, h = b
    return [x, y, x + w, y + h]


def badcases(coco_gt, preds, img_ids, name2id, file_of):
    """逐图：漏检 / 误检 / 低置信。preds 为模型预测列表（fine_tuned 优先，无则 pretrained）。"""
    by_img = {}
    for p in preds:
        by_img.setdefault(p["image_id"], []).append(p)
    id2name = {v: k for k, v in name2id.items()}
    rows = []
    for i in img_ids:
        gts = [a for a in coco_gt.dataset["annotations"] if a["image_id"] == i and not a.get("iscrowd")]
        ps = sorted(by_img.get(i, []), key=lambda p: -p["score"])
        used = [False] * len(ps)
        miss = []
        for g in gts:
            gb = xywh_to_xyxy(g["bbox"])
            best, bi = 0.0, -1
            for k, p in enumerate(ps):
                if used[k]:
                    continue
                iou = iou_xyxy(gb, xywh_to_xyxy(p["bbox"]))
                if iou > best:
                    best, bi = iou, k
            if best >= 0.5 and bi >= 0:
                used[bi] = True
            else:
                miss.append(float(best))
        fp = [p for k, p in enumerate(ps) if not used[k] and p["score"] >= 0.5]
        conf_max = max([p["score"] for p in ps], default=0.0)
        if miss or fp or conf_max < 0.3:
            rows.append({
                "image_id": int(i),
                "file_name": file_of(i),
                "slice": [],
                "n_gt": len(gts),
                "n_pred": len(ps),
                "missed": len(miss),
                "fp": len(fp),
                "best_miss_iou": round(max(miss), 3) if miss else None,
                "conf_max": round(conf_max, 3),
            })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--preds-dir", default="", help="预测缓存目录（默认 eval/coco_metrics.json 所在目录）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--badcases-out", default="", help="badcases.jsonl 输出")
    ap.add_argument("--boot", type=int, default=100, help="切片级 bootstrap 轮次（0=不算 CI）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--min-n-gt", type=int, default=20, help="切片 GT 数低于该值标记 insufficient")
    args = ap.parse_args()

    import pycocotools
    from pycocotools.coco import COCO

    ann_dir = os.path.join(args.dataset, "annotations")
    gt_path = os.path.join(ann_dir, "instances_test.json")
    if not os.path.isfile(gt_path):
        raise SystemExit(f"缺少评测标注：{gt_path}")
    coco_gt = COCO(gt_path)
    img_dir = os.path.join(args.dataset, "images")
    preds_dir = args.preds_dir or os.path.dirname(os.path.abspath(args.out)) or "."
    preds_ft = load_preds_cache(preds_cache_path(preds_dir, "fine_tuned"), None)
    if preds_ft is None:
        raise SystemExit(f"缺少 fine_tuned 预测缓存：{preds_cache_path(preds_dir, 'fine_tuned')}（先跑「COCO 真实 mAP 评测」）")
    preds_pt = load_preds_cache(preds_cache_path(preds_dir, "pretrained"), None)
    if preds_pt is None:
        preds_pt = []

    slices = compute_slices(coco_gt, img_dir, ["all", "small", "medium", "large", "crowded", "low_light", "groups"])
    name2id = {c["name"]: c["id"] for c in coco_gt.loadCats(coco_gt.getCatIds())}
    file_of = lambda i: coco_gt.loadImgs(int(i))[0]["file_name"]

    out_rows = []
    for name, s in slices.items():
        ids = s["img_ids"]
        ft = eval_slice(coco_gt, preds_ft, ids)
        pt = eval_slice(coco_gt, preds_pt, ids)
        row = {
            "slice": name,
            "rule": s["rule"],
            "n_img": s["n_img"],
            "n_gt": s["n_gt"],
            "mAP50_ft": (ft or {}).get("mAP50"),
            "mAP50_pt": (pt or {}).get("mAP50"),
            "delta": round((ft or {}).get("mAP50", 0) - (pt or {}).get("mAP50", 0), 4) if ft and pt else None,
            "insufficient": s["n_gt"] < args.min_n_gt,
        }
        if args.boot and ft and pt and s["n_gt"] >= args.min_n_gt:
            ids_list = sorted(int(i) for i in ids)
            ci = bootstrap_ci(coco_gt, preds_ft, preds_pt, n_boot=args.boot, seed=args.seed, sub_ids=ids_list)
            row["delta_ci"] = (ci or {}).get("mAP50", {}).get("delta")
        out_rows.append(row)
    out_rows.sort(key=lambda r: (r["delta"] is None, r["delta"] if r["delta"] is not None else 9))

    report = {
        "task": "切片评测（复用预测缓存）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": os.path.abspath(args.dataset),
        "images": len(coco_gt.getImgIds()),
        "slices": out_rows,
        "cost": {"elapsedMs": 0},
    }
    write_json_atomic(args.out, report)

    if args.badcases_out:
        rows = badcases(coco_gt, preds_ft, [int(i) for i in coco_gt.getImgIds()], name2id, file_of)
        # 标注每张坏例图所属的弱切片
        weak = [r["slice"] for r in out_rows if r["slice"] != "all" and (r["delta"] is None or r["delta"] < 0)]
        for row in rows:
            row["slice"] = [w for w in weak if row["image_id"] in slices.get(w, {}).get("img_ids", set())]
        write_jsonl_atomic(args.badcases_out, rows)
        report["badcases"] = len(rows)
        print(f"坏例：{len(rows)} 张（badcases.jsonl）")
    write_json_atomic(args.out, report)
    print("切片结果：")
    for r in out_rows:
        print(f"  {r['slice']:10s} n_img={r['n_img']:4d} n_gt={r['n_gt']:5d} Δ={r['delta'] if r['delta'] is not None else '—'}"
              f" CI={r.get('delta_ci') or '—'} {'[样本不足]' if r['insufficient'] else ''}")
    print(f"写入 {args.out}")


if __name__ == "__main__":
    main()
