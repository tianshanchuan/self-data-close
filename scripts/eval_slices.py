#!/usr/bin/env python3
"""切片评测 + 坏例落表：只读「所选 eval.coco-map 版本」快照里的预测缓存，按切片算 mAP50 与 Δ（含 CI），输出 badcases.jsonl。

血缘（第一档修复）：
- 输入是 eval.coco-map 的某个版本目录（--eval-dir），数据集路径、权重、预测缓存都从这次评测里取；
- 预测缓存的 meta_key 必须与该评测报告记录的 cache_keys 一致，否则拒绝（exit 2）；
- slices.json 记录 source_metrics_sha1 / dataset / weights，门禁据此校验两份结果出自同一次评测。

切片口径（第二档修复）：
- small / medium / large：COCO areaRng 口径（只评该面积段的目标），不是「含该面积目标的图」；
- kitchen / traffic：只评该类别组（catIds）；
- crowded / low_light：图像级切片（只在这些图上评全部类别）；
- 点估计与 CI 用同一实现（_coco_shared.AP50Table），crowd 标注保留为忽略区域。
"""
import argparse
import json
import os
import sys
import time

from _common import normalize_input_dirs, write_json_atomic, write_jsonl_atomic
from _coco_shared import bootstrap_ci, compute_slices, eval_slice, load_preds_cache, preds_cache_path, quiet, read_cache_key, sha1_file


def iou_xyxy(a, b):
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    iw, ih = max(0.0, min(ax2, bx2) - max(ax1, bx1)), max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = iw * ih
    ua = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / ua if ua > 0 else 0.0


def xyxy(b):
    x, y, w, h = b
    return [x, y, x + w, y + h]


def badcases(coco_gt, preds, img_ids, file_of):
    """逐图：漏检 / 误检 / 分类混淆 / 低置信。匹配按类别（同类 IoU≥0.5 才算命中）。"""
    by_img = {}
    for p in preds:
        by_img.setdefault(p["image_id"], []).append(p)
    gts_by = {}
    for a in coco_gt.dataset["annotations"]:
        if not a.get("iscrowd"):
            gts_by.setdefault(a["image_id"], []).append(a)
    id2name = {c["id"]: c["name"] for c in coco_gt.loadCats(coco_gt.getCatIds())}
    rows = []
    for i in img_ids:
        gts = gts_by.get(i, [])
        ps = sorted(by_img.get(i, []), key=lambda p: -p["score"])
        used = [False] * len(ps)
        missed, confused = [], 0
        for g in gts:
            gb = xyxy(g["bbox"])
            best, bi, best_any = 0.0, -1, 0.0
            for k, p in enumerate(ps):
                iou = iou_xyxy(gb, xyxy(p["bbox"]))
                if p["score"] >= 0.25:
                    best_any = max(best_any, iou)
                if used[k] or p["category_id"] != g["category_id"]:
                    continue
                if iou > best:
                    best, bi = iou, k
            if best >= 0.5 and bi >= 0:
                used[bi] = True
            else:
                missed.append(id2name.get(g["category_id"], str(g["category_id"])))
                if best_any >= 0.5:
                    confused += 1  # 位置对了、类别错了
        fp = [p for k, p in enumerate(ps) if not used[k] and p["score"] >= 0.5]
        conf_max = max([p["score"] for p in ps], default=0.0)
        if missed or fp or conf_max < 0.3:
            worst = max(set(missed), key=missed.count) if missed else None
            rows.append({
                "image_id": int(i), "file_name": file_of(i), "slice": [],
                "n_gt": len(gts), "n_pred": len(ps), "missed": len(missed), "confused": confused,
                "fp": len(fp), "worst_class": worst, "conf_max": round(conf_max, 3),
            })
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval-dir", required=True, help="eval.coco-map 的版本目录（含 coco_metrics.json 与 preds_*.json）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--badcases-out", default="")
    ap.add_argument("--boot", type=int, default=300, help="切片级 bootstrap 轮次（0=不算 CI）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--min-n-gt", type=int, default=20, help="切片有效 GT 数低于该值标记 insufficient")
    args = normalize_input_dirs(ap.parse_args())

    t0 = time.time()
    metrics_path = os.path.join(args.eval_dir, "coco_metrics.json")
    if not os.path.isfile(metrics_path):
        print(f"缺少评测结果：{metrics_path}（输入必须是 eval.coco-map 的版本目录）")
        sys.exit(2)
    metrics = json.load(open(metrics_path, encoding="utf-8"))
    dataset = metrics.get("dataset") or ""
    gt_path = os.path.join(dataset, "annotations", "instances_test.json")
    if not os.path.isfile(gt_path):
        print(f"评测记录的数据集已不可用：{gt_path}")
        sys.exit(2)

    keys = metrics.get("cache_keys") or {}
    caches = {}
    for label in ("fine_tuned", "pretrained"):
        path = preds_cache_path(args.eval_dir, label)
        got = read_cache_key(path)
        if label in keys and got != keys[label]:
            print(f"预测缓存与评测不一致：{os.path.basename(path)} 的指纹 {got} ≠ 评测记录 {keys[label]}（拒绝用错模型/错数据的预测）")
            sys.exit(2)
        caches[label] = load_preds_cache(path, keys.get(label)) if label in keys else load_preds_cache(path, None)
    preds_ft, preds_pt = caches["fine_tuned"], caches["pretrained"] or []
    if preds_ft is None:
        print("该评测版本没有微调模型预测（只评了基线），切片对比无意义")
        sys.exit(2)
    if not keys:
        print("⚠ 该评测版本早于缓存指纹记录，无法校验预测归属（结果仅供参考）")

    from pycocotools.coco import COCO

    with quiet():
        coco_gt = COCO(gt_path)
    img_dir = os.path.join(dataset, "images")
    specs = compute_slices(coco_gt, img_dir, ["all", "areas", "crowded", "low_light", "groups"])
    file_of = lambda i: coco_gt.loadImgs(int(i))[0]["file_name"]

    rows = []
    for name, sp in specs.items():
        ft = eval_slice(coco_gt, preds_ft, sp)
        pt = eval_slice(coco_gt, preds_pt, sp) if preds_pt else None
        row = {
            "slice": name, "rule": sp["rule"], "n_img": sp["n_img"], "n_gt": sp["n_gt"],
            "mAP50_ft": (ft or {}).get("mAP50"), "mAP50_pt": (pt or {}).get("mAP50"),
            "delta": round(ft["mAP50"] - pt["mAP50"], 4) if ft and pt else None,
            "insufficient": sp["n_gt"] < args.min_n_gt,
        }
        if args.boot and ft and pt and not row["insufficient"]:
            ci = bootstrap_ci(coco_gt, preds_ft, preds_pt, n_boot=args.boot, seed=args.seed,
                              sub_ids=sp.get("img_ids"), cat_ids=sp.get("cat_ids"), area_rng=sp.get("area"))
            if ci:
                row["delta_ci"] = ci["mAP50"]["delta"]
                row["ci_method"] = ci["delta"]["method"]
                row["ci_bias"] = ci["delta"]["bias"]
        rows.append(row)
    rows.sort(key=lambda r: (r["slice"] != "all", r["delta"] is None, r["delta"] if r["delta"] is not None else 9))

    ft_res = next((r for r in metrics.get("results", []) if r.get("label") == "fine_tuned"), {})
    report = {
        "task": "切片评测（绑定 eval.coco-map 版本）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_metrics": os.path.abspath(metrics_path),
        "source_metrics_sha1": sha1_file(metrics_path),
        "source_eval_run": (metrics.get("inputs") or {}).get("run_id", ""),
        "dataset": dataset,
        "weights": ft_res.get("weights", ""),
        "cache_keys": keys,
        "images": len(coco_gt.getImgIds()),
        "boot": args.boot,
        "slices": rows,
    }
    if args.badcases_out:
        bad = badcases(coco_gt, preds_ft, sorted(int(i) for i in coco_gt.getImgIds()), file_of)
        weak = [r["slice"] for r in rows if r["slice"] != "all" and r["delta"] is not None and r["delta"] < 0]
        for b in bad:
            b["slice"] = [w for w in weak if b["image_id"] in specs[w]["member_ids"]]
        write_jsonl_atomic(args.badcases_out, bad)
        report["badcases"] = len(bad)
        print(f"坏例：{len(bad)} 张（按类别匹配；含分类混淆统计）")
    report["cost"] = {"elapsedMs": int((time.time() - t0) * 1000), "images": report["images"]}
    write_json_atomic(args.out, report)
    print(f"切片结果（评测 {os.path.basename(os.path.dirname(os.path.abspath(metrics_path)))}，数据集 {dataset}）：")
    for r in rows:
        print(f"  {r['slice']:10s} n_img={r['n_img']:4d} n_gt={r['n_gt']:5d} Δ={r['delta'] if r['delta'] is not None else '—'}"
              f" CI={r.get('delta_ci') or '—'}{'（' + r['ci_method'] + '）' if r.get('ci_method') == 'basic' else ''} {'[样本不足]' if r['insufficient'] else ''}")
    print(f"写入 {args.out}（{report['cost']['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
