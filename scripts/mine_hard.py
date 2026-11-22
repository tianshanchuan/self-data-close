#!/usr/bin/env python3
"""难例挖掘：从「未进入当前数据集」的 COCO val2017 图里按规则/不确定性挑候选，输出难例池与随机对照池。

策略：
- rule-crowded：每图 GT 框 ≥15；
- rule-lowlight：HSV V 均值 <70；
- rule-class：目标类别组（kitchen/traffic）的 GT 框数 ≥3；
- uncertainty：用当前模型在候选图上推理，取「最大置信度在 0.2–0.5」或「预测框数 ≥12」的图（模型不确定 = 疑似难例）；
- random：随机抽样同样数量（对照组）。

注意：COCO 候选图自带 GT —— 这里是模拟「挖掘 → 标注回填」流程，真实业务中该步后接人工标注。
"""
import argparse
import json
import os
import random
import time

from _common import write_json_atomic, write_jsonl_atomic

KITCHEN = {"knife", "fork", "spoon", "bowl", "wine glass", "cup", "bottle"}
TRAFFIC = {"car", "bus", "truck", "traffic light", "motorcycle", "bicycle"}


def hsv_mean_v(path):
    from PIL import Image
    import numpy as np

    return float(np.asarray(Image.open(path).convert("HSV"))[:, :, 2].mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--coco-dir", required=True)
    ap.add_argument("--dataset", required=True, help="当前数据集目录（manifest 里的 image_id 视为已入集，需排除）")
    ap.add_argument("--weights", required=True, help="当前模型权重（用于不确定性挖掘）")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--pool-limit", type=int, default=800, help="参与不确定性推理的候选图上限（控制耗时）")
    ap.add_argument("--add-n", type=int, default=300, help="难例池目标数量")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    import numpy as np
    import pyarrow.parquet as pq

    t0 = time.time()
    ann_path = os.path.join(args.coco_dir, "annotations", "instances_val2017.json")
    img_root = os.path.join(args.coco_dir, "val2017")
    coco = json.load(open(ann_path, encoding="utf-8"))
    cats = {c["id"]: c["name"] for c in coco["categories"]}
    anns_by = {}
    for a in coco["annotations"]:
        if a.get("iscrowd"):
            continue
        anns_by.setdefault(a["image_id"], []).append(a)
    base_ids = {r["image_id"] for r in pq.read_table(os.path.join(args.dataset, "manifest.parquet")).to_pylist()}
    pool = [im for im in coco["images"] if im["id"] not in base_ids and len(anns_by.get(im["id"], [])) > 0]
    rng = random.Random(args.seed)
    rng.shuffle(pool)
    pool = pool[: args.pool_limit]
    print(f"候选池：未入集且有标注 {len(pool)} 张（base {len(base_ids)} 张已排除）")

    # 规则策略
    rule_hits = {}
    for strategy in ["crowded", "lowlight", "class"]:
        rule_hits[strategy] = []
    for im in pool:
        anns = anns_by.get(im["id"], [])
        if len(anns) >= 15:
            rule_hits["crowded"].append(im["id"])
        v = None
        p = os.path.join(img_root, im["file_name"])
        if os.path.isfile(p):
            try:
                v = hsv_mean_v(p)
            except Exception:
                v = None
        if v is not None and v < 70:
            rule_hits["lowlight"].append(im["id"])
        cat_names = [cats.get(a["category_id"], "") for a in anns]
        if sum(1 for n in cat_names if n in KITCHEN | TRAFFIC) >= 3:
            rule_hits["class"].append(im["id"])

    # 不确定性策略：模型在候选上推理
    import torch
    from ultralytics import YOLO

    model = YOLO(args.weights)
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    uncertain, inferred = [], 0
    for im in pool:
        p = os.path.join(img_root, im["file_name"])
        if not os.path.isfile(p):
            continue
        try:
            res = model.predict(p, conf=0.2, iou=0.6, imgsz=640, verbose=False, device=dev)
        except Exception:
            continue
        inferred += 1
        if not res or res[0].boxes is None:
            continue
        n = len(res[0].boxes)
        maxc = float(res[0].boxes.conf.max().item()) if n else 0.0
        if 0.2 <= maxc <= 0.5 or n >= 12:
            uncertain.append(im["id"])
    print(f"不确定性：推理 {inferred} 张，命中 {len(uncertain)} 张（{time.time() - t0:.1f}s）")

    picked, seen = [], set()
    for strategy, ids in [("rule-crowded", rule_hits["crowded"]), ("rule-lowlight", rule_hits["lowlight"]),
                          ("rule-class", rule_hits["class"]), ("uncertainty", uncertain)]:
        for i in ids:
            if i in seen:
                continue
            seen.add(i)
            picked.append({
                "image_id": int(i), "file_name": next(im["file_name"] for im in pool if im["id"] == i),
                "strategy": strategy, "n_gt": len(anns_by.get(i, [])),
            })
            if len(picked) >= args.add_n:
                break
        if len(picked) >= args.add_n:
            break
    picked = picked[: args.add_n]
    # 随机对照池：从未被难例策略选中的候选里随机抽同样数量
    rest = [im for im in pool if im["id"] not in {x["image_id"] for x in picked}]
    rng.shuffle(rest)
    control = [{
        "image_id": int(im["id"]), "file_name": im["file_name"], "strategy": "random",
        "n_gt": len(anns_by.get(im["id"], [])),
    } for im in rest[: len(picked)]]

    # 策略命中率与切片分布
    report = {
        "task": "难例挖掘（规则 + 不确定性 + 随机对照）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pool": len(pool),
        "picked": len(picked),
        "control": len(control),
        "byStrategy": {
            "rule-crowded": sum(1 for x in picked if x["strategy"] == "rule-crowded"),
            "rule-lowlight": sum(1 for x in picked if x["strategy"] == "rule-lowlight"),
            "rule-class": sum(1 for x in picked if x["strategy"] == "rule-class"),
            "uncertainty": sum(1 for x in picked if x["strategy"] == "uncertainty"),
            "random": len(control),
        },
        "ruleHits": {k: len(v) for k, v in rule_hits.items()},
        "inferredPool": inferred,
        "cost": {"elapsedMs": int((time.time() - t0) * 1000), "imagesPerSecond": round(inferred / max(0.001, time.time() - t0), 2)},
        "note": "候选图来自 COCO val2017 且未入当前数据集；GT 已存在，此处模拟「挖掘→标注回填」",
    }
    os.makedirs(args.out_dir, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out_dir, "hard_pool.jsonl"), picked)
    write_jsonl_atomic(os.path.join(args.out_dir, "random_pool.jsonl"), control)
    write_json_atomic(os.path.join(args.out_dir, "mining_report.json"), report)
    print(f"难例池 {len(picked)} 张（策略分布 {report['byStrategy']}），随机对照 {len(control)} 张")
    print(f"写入 {args.out_dir}（{report['cost']['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
