#!/usr/bin/env python3
"""难例挖掘：从「未进入当前数据集」的 COCO val2017 图里按规则/不确定性挑候选，输出难例池与随机对照池。

策略：
- rule-crowded：每图 GT 框 ≥15；
- rule-lowlight：HSV V 均值 <70；
- rule-class：目标类别组（kitchen/traffic）的 GT 框数 ≥3；
- uncertainty：用当前模型在候选图上推理，取「最大置信度在 0.2–0.5」或「预测框数 ≥12」的图（模型不确定 = 疑似难例）；
- random：随机抽样同样数量（对照组）。

注意：COCO 候选图自带 GT —— 这里是模拟「挖掘 → 标注回填」流程，真实业务中该步后接人工标注。

第三档修复：
- 需求单驱动：--requirement 给出目标切片时，目标切片对应的规则优先占满名额，不足再按其它规则/不确定性补齐；
- 随机对照从「全部候选」独立抽样（允许与难例池重叠），不再先剔除难例——否则对照组被系统性变简单，夸大定向收益；
- 多轮：--dataset 可以是上一轮扩展集，其 manifest 已包含整条血缘链的图，自动排除；
- 不确定性推理批量化。
"""
import argparse
import json
import os
import random
import time

from _common import CROWDED_MIN_GT, LOWLIGHT_MAX_V, normalize_input_dirs, write_json_atomic, write_jsonl_atomic

MINE_IMGSZ = 640
MINE_CONF = 0.2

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
    ap.add_argument("--requirement", default="", help="loop.requirement 版本目录或 requirement.json（可选）")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--imgsz", type=int, default=0, help="推理分辨率；0 = 跟随该权重训练时的分辨率（无记录则 640）")
    ap.add_argument("--conf", type=float, default=0.2, help="不确定性挖掘的置信度下限")
    args = normalize_input_dirs(ap.parse_args())
    # C2：挖掘口径跟随训练 / 评测分辨率，避免「用 640 挖、用 320 训」的错配
    global MINE_IMGSZ, MINE_CONF
    MINE_CONF = args.conf
    MINE_IMGSZ = args.imgsz
    if not MINE_IMGSZ:
        try:
            d = os.path.abspath(args.weights)
            for _ in range(4):
                d = os.path.dirname(d)
            MINE_IMGSZ = int(json.load(open(os.path.join(d, "train_report.json"), encoding="utf-8")).get("imgsz") or 640)
        except (OSError, ValueError, TypeError):
            MINE_IMGSZ = 640
    print(f"挖掘推理口径：imgsz={MINE_IMGSZ}（{'参数' if args.imgsz else '跟随训练'}）· conf≥{MINE_CONF}")

    # 需求单 ↔ 挖掘模型一致性：需求单描述的是「某个模型」的弱点，就必须用那个模型的不确定性来挖
    req_lineage = "none"
    if args.requirement:
        rp0 = os.path.join(args.requirement, "requirement.json") if os.path.isdir(args.requirement) else args.requirement
        try:
            req0 = json.load(open(rp0, encoding="utf-8"))
        except (OSError, ValueError):
            req0 = None
        if req0 is None:
            raise SystemExit(f"需求单不可读：{rp0}")
        src_w = req0.get("source_weights") or ""
        if not src_w:
            req_lineage = "missing"
            print("⚠ 需求单没有记录来源模型（旧口径）：无法核对挖掘模型是否就是暴露该弱点的模型——建议按新链路重跑台账与需求单")
        elif not os.path.isfile(src_w):
            req_lineage = "source-missing"
            print(f"⚠ 需求单来源权重已不存在：{src_w}")
        else:
            from _coco_shared import sha1_file

            if sha1_file(src_w) != sha1_file(args.weights):
                raise SystemExit(f"模型不一致：需求单来自评测 {req0.get('source_eval_run') or '—'} 的权重 {src_w}，"
                                 f"本次挖掘用的是 {args.weights}——把挖掘的权重输入改成需求单来源的那个版本")
            req_lineage = "ok"
            print(f"需求单血缘：来源评测 {req0.get('source_eval_run') or '—'}，挖掘模型与其一致")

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
        if len(anns) >= CROWDED_MIN_GT:
            rule_hits["crowded"].append(im["id"])
        v = None
        p = os.path.join(img_root, im["file_name"])
        if os.path.isfile(p):
            try:
                v = hsv_mean_v(p)
            except Exception:
                v = None
        if v is not None and v < LOWLIGHT_MAX_V:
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
    items = [(im["id"], os.path.join(img_root, im["file_name"])) for im in pool]
    items = [(i, p) for i, p in items if os.path.isfile(p)]
    bs = max(1, args.batch)
    for k in range(0, len(items), bs):
        chunk = items[k:k + bs]
        try:
            res = model.predict([p for _, p in chunk], conf=MINE_CONF, iou=0.6, imgsz=MINE_IMGSZ, verbose=False, device=dev, batch=len(chunk))
        except Exception:  # noqa: BLE001
            continue
        for (iid, _), r in zip(chunk, res or []):
            inferred += 1
            if r is None or r.boxes is None:
                continue
            n = len(r.boxes)
            maxc = float(r.boxes.conf.max().item()) if n else 0.0
            if 0.2 <= maxc <= 0.5 or n >= 12:
                uncertain.append(iid)
    print(f"不确定性：推理 {inferred} 张，命中 {len(uncertain)} 张（{time.time() - t0:.1f}s）")

    req = {}
    if args.requirement:
        rp = os.path.join(args.requirement, "requirement.json") if os.path.isdir(args.requirement) else args.requirement
        try:
            req = json.load(open(rp, encoding="utf-8"))
        except (OSError, ValueError):
            req = {}
    target = (req or {}).get("target_slice") or ""
    shift_kind, shift_sev = None, None
    if target.startswith("shift:"):
        shift_kind = target.split(":", 1)[1]
        shift_sev = int(((req or {}).get("degrade") or {}).get("severity") or 3)
    slice_to_rule = {"crowded": "rule-crowded", "low_light": "rule-lowlight", "kitchen": "rule-class", "traffic": "rule-class"}
    order = [("rule-crowded", rule_hits["crowded"]), ("rule-lowlight", rule_hits["lowlight"]),
             ("rule-class", rule_hits["class"]), ("uncertainty", uncertain)]
    first = slice_to_rule.get(target)
    if first:
        order.sort(key=lambda x: 0 if x[0] == first else 1)
    elif target in ("small", "medium", "large"):
        # 面积切片：按候选图里该面积段目标数排序作为首选规则
        lo, hi = {"small": (0, 32 * 32), "medium": (32 * 32, 96 * 96), "large": (96 * 96, 1e10)}[target]
        area_hits = sorted((im["id"] for im in pool if any(lo <= a["area"] < hi for a in anns_by.get(im["id"], []))),
                           key=lambda i: -sum(1 for a in anns_by.get(i, []) if lo <= a["area"] < hi))
        order.insert(0, (f"rule-{target}", area_hits))
    if shift_kind:
        # 域偏移目标：在「退化后的候选图」上看模型不确定性（模型在该域里没把握的图优先），不足用随机补齐
        from _shift import degrade
        from PIL import Image

        shift_scores = []
        for k in range(0, len(items), bs):
            chunk = items[k:k + bs]
            ims = []
            for iid, pth in chunk:
                with Image.open(pth) as im0:
                    ims.append(degrade(im0, shift_kind, shift_sev, os.path.basename(pth)))
            try:
                res = model.predict(ims, conf=MINE_CONF, iou=0.6, imgsz=MINE_IMGSZ, verbose=False, device=dev, batch=len(ims))
            except Exception:  # noqa: BLE001
                continue
            for (iid, _), r in zip(chunk, res or []):
                n = len(r.boxes) if r is not None and r.boxes is not None else 0
                maxc = float(r.boxes.conf.max().item()) if n else 0.0
                gt = len(anns_by.get(iid, []))
                # 漏得越多（GT 多、检出少）、置信越低，越难
                shift_scores.append((iid, (gt - n) + (1.0 - maxc)))
        shift_scores.sort(key=lambda x: -x[1])
        order = [(f"shift-{shift_kind}", [i for i, _ in shift_scores])] + order
    picked, seen = [], set()
    for strategy, ids in order:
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
    if shift_kind:
        for x in picked:
            x["degrade"] = {"kind": shift_kind, "severity": shift_sev}
    # 随机对照池：从「全部候选」里独立随机抽同样数量（允许与难例池重叠）
    rest = list(pool)  # 从全部候选独立抽样（允许与难例池重叠），避免对照组被系统性变简单
    random.Random(args.seed + 1).shuffle(rest)
    control = [{
        "image_id": int(im["id"]), "file_name": im["file_name"], "strategy": "random",
        "n_gt": len(anns_by.get(im["id"], [])),
    } for im in rest[: len(picked)]]
    if shift_kind:
        for x in control:
            x["degrade"] = {"kind": shift_kind, "severity": shift_sev}  # 对照组施加同样退化：差别只在「选哪些图」
    overlap = len({x["image_id"] for x in picked} & {x["image_id"] for x in control})
    def dist(rows):
        ids = [r["image_id"] for r in rows]
        n = max(1, len(ids))
        return {
            "crowded": round(sum(1 for i in ids if i in set(rule_hits["crowded"])) / n, 3),
            "lowlight": round(sum(1 for i in ids if i in set(rule_hits["lowlight"])) / n, 3),
            "class": round(sum(1 for i in ids if i in set(rule_hits["class"])) / n, 3),
            "avg_gt": round(sum(r["n_gt"] for r in rows) / n, 2),
        }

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
        "byStrategyAll": dict(__import__("collections").Counter(x["strategy"] for x in picked)),
        "ruleHits": {k: len(v) for k, v in rule_hits.items()},
        "requirement": {"target_slice": target or None, "rule_first": order[0][0] if order else None,
                        "source": args.requirement or None, "lineage": req_lineage},
        "controlOverlap": overlap,
        "sliceShare": {"hard": dist(picked), "control": dist(control)},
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
