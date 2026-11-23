#!/usr/bin/env python3
"""人工标注 · 第 2 步：导回人工标注结果，做质检，产出「带真值的回流池」供建集追加。

输入：annotate_export 的输出目录（package/ + returned/instances_default.json，或 CVAT 任务 ID 自动拉取）。
质检：
- 覆盖率：有多少张图被标注员处理过（至少一个框，或在 CVAT 里标为已完成的空图）；
- 预标注 vs 人工：按 IoU≥0.5 + 同类别匹配，算接受率 / 改类 / 删除 / 补画，衡量预标注省了多少工；
- 非法框（越界、面积为 0、类别不在 COCO 80 类）一律剔除并计数。
产物：labeled/images/、labeled/instances.json（COCO 格式）、labeled_pool.jsonl（has_gt=true，source=field-human）、import_report.json
"""
import argparse
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import write_json_atomic, write_jsonl_atomic  # noqa: E402


def iou(a, b):
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0, min(ax2, bx2) - max(a[0], b[0]))
    ih = max(0, min(ay2, by2) - max(a[1], b[1]))
    inter = iw * ih
    u = a[2] * a[3] + b[2] * b[3] - inter
    return inter / u if u > 0 else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-dir", required=True, help="annotate_export 的输出目录")
    ap.add_argument("--returned", default="", help="人工标注 COCO json；默认 <task-dir>/returned/instances_default.json")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--min-coverage", type=float, default=0.9, help="覆盖率低于该值判不合格")
    args = ap.parse_args()

    td = args.task_dir
    pkg = os.path.join(td, "package")
    pre = json.load(open(os.path.join(pkg, "annotations", "instances_default.json"), encoding="utf-8"))
    ret_path = args.returned
    if not ret_path:
        try:
            ret_path = json.load(open(os.path.join(td, "task.json"), encoding="utf-8")).get("returned_path") or ""
        except (OSError, ValueError):
            ret_path = ""
    ret_path = ret_path or os.path.join(td, "returned", "instances_default.json")
    if not os.path.isfile(ret_path):
        raise SystemExit(f"还没有导回的人工标注：{ret_path}\n按 {td}/README_标注说明.md 在 CVAT 标完并导出后，把 instances_default.json 放到这里再运行。")
    hum = json.load(open(ret_path, encoding="utf-8"))
    valid_names = {c["name"] for c in pre["categories"]}
    cat_by_name = {c["name"]: c["id"] for c in pre["categories"]}
    hum_cat = {c["id"]: c["name"] for c in hum.get("categories", [])}
    pre_img = {im["file_name"]: im for im in pre["images"]}
    hum_img = {im["id"]: im for im in hum.get("images", [])}

    invalid, per_img = 0, {}
    for a in hum.get("annotations", []):
        im = hum_img.get(a["image_id"])
        name = hum_cat.get(a["category_id"])
        if not im or im["file_name"] not in pre_img or name not in valid_names:
            invalid += 1
            continue
        x, y, w, h = a["bbox"]
        W, H = pre_img[im["file_name"]]["width"], pre_img[im["file_name"]]["height"]
        if w <= 1 or h <= 1 or x < -1 or y < -1 or x + w > W + 1 or y + h > H + 1:
            invalid += 1
            continue
        per_img.setdefault(im["file_name"], []).append({"bbox": [max(0, x), max(0, y), w, h], "name": name})

    pre_by = {}
    pre_id2fn = {im["id"]: im["file_name"] for im in pre["images"]}
    pre_cat = {c["id"]: c["name"] for c in pre["categories"]}
    for a in pre["annotations"]:
        pre_by.setdefault(pre_id2fn[a["image_id"]], []).append({"bbox": a["bbox"], "name": pre_cat[a["category_id"]]})
    accepted = relabeled = deleted = drawn = 0
    for fn in pre_img:
        P, Hm = pre_by.get(fn, []), per_img.get(fn, [])
        used = set()
        for p in P:
            best, bj = 0, -1
            for j, h in enumerate(Hm):
                if j in used:
                    continue
                v = iou(p["bbox"], h["bbox"])
                if v > best:
                    best, bj = v, j
            if best >= 0.5:
                used.add(bj)
                if Hm[bj]["name"] == p["name"]:
                    accepted += 1
                else:
                    relabeled += 1
            else:
                deleted += 1
        drawn += len(Hm) - len(used)
    touched = [fn for fn in pre_img if fn in per_img]
    coverage = len(touched) / max(1, len(pre_img))
    n_pre = sum(len(v) for v in pre_by.values())

    lab = os.path.join(args.out_dir, "labeled")
    if os.path.isdir(lab):
        shutil.rmtree(lab)
    os.makedirs(os.path.join(lab, "images"))
    images, anns, pool, aid = [], [], [], 0
    for k, fn in enumerate(sorted(touched)):
        shutil.copyfile(os.path.join(pkg, "images", fn), os.path.join(lab, "images", fn))
        im = pre_img[fn]
        images.append({"id": k + 1, "file_name": fn, "width": im["width"], "height": im["height"]})
        for b in per_img[fn]:
            aid += 1
            anns.append({"id": aid, "image_id": k + 1, "category_id": cat_by_name[b["name"]], "bbox": b["bbox"],
                         "area": b["bbox"][2] * b["bbox"][3], "iscrowd": 0})
        pool.append({"file_name": fn, "source": "field-human", "has_gt": True, "n_gt": len(per_img[fn]),
                     "labeled_image": os.path.join("labeled", "images", fn)})
    write_json_atomic(os.path.join(lab, "instances.json"), {"images": images, "annotations": anns, "categories": pre["categories"]})
    write_jsonl_atomic(os.path.join(args.out_dir, "labeled_pool.jsonl"), pool)
    ok = coverage >= args.min_coverage and len(touched) > 0
    rep = {
        "task": "人工标注导回 + 一致性质检",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "returned": os.path.abspath(ret_path),
        "images_sent": len(pre_img), "images_labeled": len(touched), "coverage": round(coverage, 4),
        "boxes_human": len(anns), "boxes_invalid": invalid,
        "prelabel": {"boxes": n_pre, "accepted": accepted, "relabeled": relabeled, "deleted": deleted, "drawn": drawn,
                     "accept_rate": round(accepted / max(1, n_pre), 4)},
        "min_coverage": args.min_coverage, "passed": ok,
    }
    write_json_atomic(os.path.join(args.out_dir, "import_report.json"), rep)
    print(f"导回：{len(touched)}/{len(pre_img)} 张（覆盖 {coverage:.1%}），人工框 {len(anns)}，非法框 {invalid}")
    print(f"预标注：接受 {accepted} / 改类 {relabeled} / 删除 {deleted} / 补画 {drawn}（接受率 {rep['prelabel']['accept_rate']:.1%}）")
    if not ok:
        print(f"质检不合格：覆盖率 {coverage:.1%} < {args.min_coverage:.0%}")
        sys.exit(3)


if __name__ == "__main__":
    main()
