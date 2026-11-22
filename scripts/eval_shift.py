#!/usr/bin/env python3
"""域偏移评测：在所选 eval.coco-map 版本的同一测试集上，施加确定性退化（低光/雾/运动模糊/压缩），
对「微调模型 vs 基线」做配对 bootstrap，输出与 slices.json 同格式的 shift 切片（切片名 shift:<kind>）。

为什么需要它：在 COCO 干净图上，预训练 yolov8n 是强基线（训练集 11.8 万图），小样本微调很难显著超过它；
而退化域上预训练模型会明显掉点，这才是「挖掘 → 定向补数 → 显著提升」能被测出来的场景，
也一一对应自动驾驶的夜间、雨雾、运动模糊问题。

输入：--eval-dir（eval.coco-map 版本目录）。数据集、两份权重、推理分辨率与阈值都取自该评测，保证可比。
退化图缓存在 --cache-dir（确定性生成，可删可重建），不入资产快照。
"""
import argparse
import json
import os
import sys
import time

from _common import normalize_input_dirs, write_json_atomic
from _coco_shared import bootstrap_ci, eval_result, load_preds_cache, predict_model, quiet, save_preds_cache, sha1_file
from _shift import KINDS, LABELS, degraded_name, write_degraded


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval-dir", required=True)
    ap.add_argument("--kinds", default=",".join(KINDS))
    ap.add_argument("--severity", type=int, default=3)
    ap.add_argument("--boot", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--cache-dir", required=True)
    ap.add_argument("--out", required=True)
    args = normalize_input_dirs(ap.parse_args())

    t0 = time.time()
    metrics_path = os.path.join(args.eval_dir, "coco_metrics.json")
    if not os.path.isfile(metrics_path):
        print(f"缺少评测结果：{metrics_path}")
        sys.exit(2)
    m = json.load(open(metrics_path, encoding="utf-8"))
    ft_res = next((r for r in m.get("results", []) if r.get("label") == "fine_tuned"), None)
    bl_res = next((r for r in m.get("results", []) if r.get("label") == "pretrained"), None)
    if not ft_res or not bl_res:
        print("该评测版本缺少微调或基线结果，无法做配对比较")
        sys.exit(2)
    dataset = m.get("dataset") or ""
    gt_path = os.path.join(dataset, "annotations", "instances_test.json")
    if not os.path.isfile(gt_path):
        print(f"评测记录的数据集已不可用：{gt_path}")
        sys.exit(2)
    imgsz, conf, iou = m.get("imgsz") or 640, m.get("conf", 0.001), m.get("iou", 0.6)
    w_ft, w_bl = ft_res.get("weights"), bl_res.get("weights")
    for w in (w_ft, w_bl):
        if not w or (w != "yolov8n.pt" and not os.path.isfile(w)):
            print(f"评测记录的权重已不可用：{w}")
            sys.exit(2)

    import torch
    from pycocotools.coco import COCO
    from ultralytics import YOLO

    with quiet():
        coco_gt = COCO(gt_path)
    name2id = {c["name"]: c["id"] for c in coco_gt.loadCats(coco_gt.getCatIds())}
    img_dir = os.path.join(dataset, "images")
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    models = {"fine_tuned": YOLO(w_ft), "pretrained": YOLO(w_bl)}
    clean = {"fine_tuned": ft_res.get("mAP50"), "pretrained": bl_res.get("mAP50")}
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    rows = []
    for kind in kinds:
        if kind not in KINDS:
            print(f"跳过未知退化类型 {kind}")
            continue
        sub = os.path.join(args.cache_dir, f"{kind}_s{args.severity}")
        os.makedirs(os.path.join(sub, "images"), exist_ok=True)
        # 1) 生成退化测试图（文件名不变，评测直接复用测试集 GT）
        made = 0
        for im in coco_gt.loadImgs(coco_gt.getImgIds()):
            src = os.path.join(img_dir, im["file_name"])
            dst = os.path.join(sub, "images", im["file_name"])
            if os.path.isfile(src) and not os.path.isfile(dst):
                write_degraded(src, dst, kind, args.severity, im["file_name"])
                made += 1
        # 2) 两模型推理（缓存键含退化类型/强度/权重/分辨率）
        preds = {}
        for label, model in models.items():
            w = w_ft if label == "fine_tuned" else w_bl
            mt = int(os.path.getmtime(w)) if os.path.isfile(w) else 0
            key = f"{m.get('inputs', {}).get('dataset_key', '')}|{kind}|s{args.severity}|{label}|{w}|{mt}|{imgsz}|{conf}|{iou}"
            cache = os.path.join(sub, f"preds_{label}.json")
            got = load_preds_cache(cache, key)
            if got is None:
                got, _ = predict_model(model, coco_gt, os.path.join(sub, "images"), name2id, imgsz, conf, iou, device, label, batch=args.batch)
                save_preds_cache(cache, key, got)
            preds[label] = got
        ev_ft = eval_result(coco_gt, preds["fine_tuned"], verbose=False)
        ev_bl = eval_result(coco_gt, preds["pretrained"], verbose=False)
        ci = bootstrap_ci(coco_gt, preds["fine_tuned"], preds["pretrained"], n_boot=args.boot, seed=args.seed,
                          check_cocoeval={"ft": ev_ft["mAP50"], "pt": ev_bl["mAP50"]}) if args.boot else None
        row = {
            "slice": f"shift:{kind}",
            "rule": f"域偏移：{LABELS[kind]}，强度 {args.severity}/5（测试图确定性退化，GT 不变）",
            "kind": kind,
            "severity": args.severity,
            "n_img": len(coco_gt.getImgIds()),
            "n_gt": len(coco_gt.getAnnIds(iscrowd=False)),
            "mAP50_ft": ev_ft["mAP50"],
            "mAP50_pt": ev_bl["mAP50"],
            "delta": round(ev_ft["mAP50"] - ev_bl["mAP50"], 4),
            "drop_ft": round((clean["fine_tuned"] or 0) - ev_ft["mAP50"], 4),
            "drop_pt": round((clean["pretrained"] or 0) - ev_bl["mAP50"], 4),
            "insufficient": False,
        }
        if ci:
            row["delta_ci"] = ci["mAP50"]["delta"]
            row["ci_method"] = ci["delta"]["method"]
            row["ci_bias"] = ci["delta"]["bias"]
        rows.append(row)
        print(f"  {row['slice']:18s} 微调 {row['mAP50_ft']:.4f}（掉 {row['drop_ft']:+.4f}） 基线 {row['mAP50_pt']:.4f}（掉 {row['drop_pt']:+.4f}）"
              f" Δ={row['delta']:+.4f} CI={row.get('delta_ci') or '—'}（新生成退化图 {made} 张）")

    rows.sort(key=lambda r: r["delta"])
    report = {
        "task": "域偏移评测（合成退化 + 配对 bootstrap）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_metrics": os.path.abspath(metrics_path),
        "source_metrics_sha1": sha1_file(metrics_path),
        "dataset": dataset,
        "weights": w_ft,
        "baseline": m.get("baseline") or {"kind": "pretrained", "weights": w_bl},
        "clean": clean,
        "severity": args.severity,
        "imgsz": imgsz,
        "slices": rows,
        "cost": {"elapsedMs": int((time.time() - t0) * 1000), "images": len(coco_gt.getImgIds()) * max(1, len(rows))},
    }
    write_json_atomic(args.out, report)
    print(f"写入 {args.out}（{report['cost']['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
