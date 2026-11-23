#!/usr/bin/env python3
"""预标注质检：把模型预标注框与「人工审核后的标注」比对，量化预标注能省多少人工。

在本平台里，COCO 真值充当「人工审核后的结果」（真实业务里是标注员修正后的框）。
逐图、逐类别按置信度从高到低贪心匹配（IoU ≥ --iou）：
- 命中（TP）：标注员直接接受；
- 改类（relabel）：框位置对（与某个未匹配真值 IoU ≥ 阈值）但类别错，标注员只需改类别；
- 误检（FP）：标注员删掉；
- 漏检（FN）：标注员从零画一个框。

输出：多个置信度阈值下的精确率 / 召回率 / 各类修改量，以及按工时模型估算的「相对从零标注节省的比例」，
并给出工时最省的推荐阈值（推送到标注平台时用它过滤预标注框）。

用法：
  prelabel_qa.py --prelabels <clean.yolo 版本目录或 prelabels.jsonl> --dataset <dataset.coco 版本目录> --out-dir <dir>
退出码：0 成功；2 输入缺失或预标注图片大部分不在该数据集里（不是同一份数据，拒绝给结论）。
"""
import argparse
import json
import os
import sys
import time

from _common import normalize_input_dirs, write_json_atomic


def iou(a, b):
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def load_gt(dataset_dir):
    """合并 train / val / test 三份标注：预标注覆盖的是数据集里的全部图片。返回 {file_name: [(name, xyxy), ...]}"""
    gt, names, found = {}, {}, False
    for split in ("train", "val", "test"):
        p = os.path.join(dataset_dir, "annotations", f"instances_{split}.json")
        if not os.path.isfile(p):
            continue
        found = True
        d = json.load(open(p, encoding="utf-8"))
        names.update({c["id"]: c["name"] for c in d.get("categories", [])})
        fname = {im["id"]: os.path.basename(im["file_name"]) for im in d.get("images", [])}
        for f in fname.values():
            gt.setdefault(f, [])
        for a in d.get("annotations", []):
            if a.get("iscrowd"):
                continue
            x, y, w, h = a["bbox"]
            gt[fname[a["image_id"]]].append((names.get(a["category_id"], str(a["category_id"])), [x, y, x + w, y + h]))
    if not found:
        raise SystemExit(f"数据集目录里没有标注文件：{dataset_dir}/annotations/instances_*.json")
    return gt


def load_prelabels(path):
    if os.path.isdir(path):
        cands = [os.path.join(path, f) for f in sorted(os.listdir(path)) if f.endswith(".jsonl")]
        if not cands:
            raise SystemExit(f"预标注目录里没有 .jsonl：{path}")
        path = cands[0]
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return path, rows


def evaluate(pred, gt, thr, iou_thr):
    """pred / gt：{file: [(name, conf?, xyxy)]}；返回该置信度阈值下的计数与逐类统计"""
    tot = {"tp": 0, "relabel": 0, "fp": 0, "fn": 0, "pred": 0, "gt": 0, "images": 0, "images_clean": 0}
    per = {}

    def pc(n):
        return per.setdefault(n, {"tp": 0, "fp": 0, "fn": 0, "relabel": 0, "gt": 0})

    for f, g in gt.items():
        if f not in pred:
            continue
        tot["images"] += 1
        ps = sorted([p for p in pred[f] if p[1] >= thr], key=lambda p: -p[1])
        tot["pred"] += len(ps)
        tot["gt"] += len(g)
        for n, _ in g:
            pc(n)["gt"] += 1
        used = [False] * len(g)
        leftover = []
        for name, conf, box in ps:  # 第一遍：同类匹配
            best, bi = iou_thr, -1
            for i, (gn, gb) in enumerate(g):
                if used[i] or gn != name:
                    continue
                v = iou(box, gb)
                if v >= best:
                    best, bi = v, i
            if bi >= 0:
                used[bi] = True
                tot["tp"] += 1
                pc(name)["tp"] += 1
            else:
                leftover.append((name, conf, box))
        edits = 0
        for name, conf, box in leftover:  # 第二遍：位置对、类别错 → 只需改类别
            best, bi = iou_thr, -1
            for i, (gn, gb) in enumerate(g):
                if used[i]:
                    continue
                v = iou(box, gb)
                if v >= best:
                    best, bi = v, i
            if bi >= 0:
                used[bi] = True
                tot["relabel"] += 1
                pc(g[bi][0])["relabel"] += 1
            else:
                tot["fp"] += 1
                pc(name)["fp"] += 1
            edits += 1
        for i, u in enumerate(used):
            if not u:
                tot["fn"] += 1
                pc(g[i][0])["fn"] += 1
                edits += 1
        if edits == 0:
            tot["images_clean"] += 1
    return tot, per


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prelabels", required=True, help="clean.yolo 版本目录或 prelabels.jsonl")
    ap.add_argument("--dataset", required=True, help="dataset.coco 版本目录（其标注视为人工审核后的结果）")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--iou", type=float, default=0.5, help="框匹配的 IoU 阈值")
    ap.add_argument("--thresholds", default="0.1,0.25,0.4,0.5,0.6,0.75", help="逗号分隔的候选置信度阈值")
    ap.add_argument("--sec-draw", type=float, default=7.0, help="从零画一个框的秒数")
    ap.add_argument("--sec-check", type=float, default=1.0, help="检查并接受一个预标注框的秒数")
    ap.add_argument("--sec-fix", type=float, default=3.0, help="改一个框的类别的秒数")
    ap.add_argument("--sec-delete", type=float, default=1.5, help="删除一个误检框的秒数")
    ap.add_argument("--min-coverage", type=float, default=0.9, help="预标注图片至少有这么大比例在数据集里，否则视为不是同一份数据")
    args = normalize_input_dirs(ap.parse_args())

    t0 = time.time()
    gt = load_gt(args.dataset)
    src, rows = load_prelabels(args.prelabels)
    smoke = any(b.get("label") == "smoke" for r in rows[:50] for b in r.get("boxes", []))
    if smoke:
        raise SystemExit("这是冒烟预标注（占位框 label=smoke），没有可质检的真实框：先运行「YOLO 预标注（真实模型）」")
    pred = {}
    for r in rows:
        f = os.path.basename(str(r.get("image", "")))
        pred[f] = [(b["label"], float(b.get("conf", 1.0)), [float(v) for v in b["xyxy"]]) for b in r.get("boxes", [])]
    inter = [f for f in pred if f in gt]
    # 同一份数据的判据：预标注图与数据集图的交集，至少占「较小一方」的 min_coverage。
    # 这样允许两种正常情况：预标注只抽检了数据集的一部分（limit=300）、预标注跑在更大的目录上（多出来的图不参与质检）。
    coverage = len(inter) / max(1, min(len(pred), len(gt)))
    sample_share = len(inter) / max(1, len(gt))
    extra = len(pred) - len(inter)
    print(f"预标注 {len(pred)} 张（{os.path.basename(src)}）；数据集 {len(gt)} 张，其中 {len(inter)} 张有预标注（抽检 {sample_share:.1%}）"
          + (f"；另有 {extra} 张不在该数据集，不参与质检" if extra else ""))
    if not inter or coverage < args.min_coverage:
        print(f"预标注与数据集只重叠 {len(inter)} 张（占较小一方 {coverage:.1%}，要求 ≥ {args.min_coverage:.0%}）：两者不是同一份数据，拒绝质检。"
              "把预标注作业的数据集输入和本作业的数据集输入选成同一个版本")
        sys.exit(2)

    thrs = sorted({float(x) for x in args.thresholds.split(",") if x.strip()})
    # 预标注生成时可能已经按某个置信度过滤过（yolov8n 默认 0.25）：低于实际最低置信度的阈值结果都一样，去掉，避免误读
    all_conf = [p[1] for ps in pred.values() for p in ps]
    floor = min(all_conf) if all_conf else 0.0
    dropped = [t for t in thrs if t < floor - 1e-9]
    thrs = [t for t in thrs if t >= floor - 1e-9]
    if dropped:
        thrs = sorted(set([round(floor, 3)] + thrs))
        print(f"预标注生成时已按置信度 ≥{floor:.2f} 过滤：阈值 {', '.join(str(t) for t in dropped)} 与 {round(floor, 3)} 等价，合并")
    table = []
    per_best = None
    for thr in thrs:
        tot, per = evaluate(pred, gt, thr, args.iou)
        p = tot["tp"] / max(1, tot["pred"])
        rcl = tot["tp"] / max(1, tot["gt"])
        # 工时：接受的框只检查；改类 = 检查 + 改；误检 = 删；漏检 = 从零画
        sec_pre = tot["tp"] * args.sec_check + tot["relabel"] * (args.sec_check + args.sec_fix) + tot["fp"] * args.sec_delete + tot["fn"] * args.sec_draw
        sec_scratch = tot["gt"] * args.sec_draw
        table.append({
            "conf": thr, "pred_boxes": tot["pred"], "gt_boxes": tot["gt"], "tp": tot["tp"], "relabel": tot["relabel"],
            "fp": tot["fp"], "fn": tot["fn"], "precision": round(p, 4), "recall": round(rcl, 4),
            "edits": tot["relabel"] + tot["fp"] + tot["fn"],
            "edit_rate": round((tot["relabel"] + tot["fp"] + tot["fn"]) / max(1, tot["gt"]), 4),
            "images_no_edit": tot["images_clean"], "images_no_edit_share": round(tot["images_clean"] / max(1, tot["images"]), 4),
            "hours_prelabel": round(sec_pre / 3600, 3), "hours_scratch": round(sec_scratch / 3600, 3),
            "saving": round(1 - sec_pre / max(1e-9, sec_scratch), 4),
        })
        table[-1]["_per"] = per
    best = max(table, key=lambda r: r["saving"])
    per_best = best.pop("_per")
    for r in table:
        r.pop("_per", None)
    per_rows = []
    for n, c in per_best.items():
        if c["gt"] == 0 and c["fp"] == 0:
            continue
        per_rows.append({"class": n, "gt": c["gt"], "recall": round(c["tp"] / max(1, c["gt"]), 4),
                         "fn": c["fn"], "fp": c["fp"], "relabel": c["relabel"]})
    per_rows.sort(key=lambda r: -r["gt"])
    worst = sorted([r for r in per_rows if r["gt"] >= 20], key=lambda r: r["recall"])[:8]

    report = {
        "task": "预标注质检（预标注 vs 审核后标注）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "prelabels": os.path.abspath(src),
        "dataset": os.path.abspath(args.dataset),
        "images_prelabeled": len(pred), "images_matched": len(inter), "coverage": round(coverage, 4),
        "sample_share": round(sample_share, 4),
        "conf_floor": round(floor, 4),
        "iou": args.iou,
        "cost_model": {"sec_draw": args.sec_draw, "sec_check": args.sec_check, "sec_fix": args.sec_fix, "sec_delete": args.sec_delete},
        "thresholds": table,
        "recommended": best,
        "per_class_at_recommended": per_rows,
        "worst_classes": worst,
        "reference": "COCO 真值充当「人工审核后的标注」；真实业务中用标注员修正后的结果",
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(args.out_dir, exist_ok=True)
    write_json_atomic(os.path.join(args.out_dir, "prelabel_qa.json"), report)
    print(f"{'conf':>5} {'预测框':>6} {'精确率':>6} {'召回率':>6} {'改类':>5} {'误检':>5} {'漏检':>5} {'免修改图':>7} {'节省':>6}")
    for r in table:
        print(f"{r['conf']:>5} {r['pred_boxes']:>6} {r['precision']:>6.3f} {r['recall']:>6.3f} {r['relabel']:>5} {r['fp']:>5} {r['fn']:>5} {r['images_no_edit_share']:>7.1%} {r['saving']:>6.1%}")
    print(f"推荐阈值 conf={best['conf']}：精确率 {best['precision']:.3f}、召回率 {best['recall']:.3f}，"
          f"人工 {best['hours_prelabel']}h vs 从零 {best['hours_scratch']}h，节省 {best['saving']:.1%}")
    if worst:
        print("召回最低的类别（真值 ≥20 框）：" + "、".join(f"{w['class']} {w['recall']:.2f}" for w in worst))
    print(f"写入 {os.path.join(args.out_dir, 'prelabel_qa.json')}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
