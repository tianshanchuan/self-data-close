#!/usr/bin/env python3
"""定向组 vs 随机组比较：同一测试集、按图像配对 bootstrap，给出「定向 − 随机」mAP50 差值的 95% CI 与结论。

输入：两份 eval.coco-map 版本目录（定向组 / 随机组，各含 coco_metrics.json 与 preds_fine_tuned.json 预测缓存）、
      两份 eval.slices 版本目录（取目标切片的 Δ 做展示）。
做法：直接拿两组微调模型在同一测试集上的预测，复用 _coco_shared.bootstrap_ci（与评测、切片同一估计器）：
      ft=定向组预测、pt=随机组预测 → delta 即「定向 − 随机」，整体与目标切片各算一次。
拒绝条件（exit 2）：两组测试集不同（GT 文件内容不一致）、缺预测缓存或缓存指纹与评测记录不一致。
"""
import argparse
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import write_json_atomic  # noqa: E402
from _coco_shared import bootstrap_ci, compute_slices, load_preds_cache, preds_cache_path, quiet, read_cache_key  # noqa: E402


def load_json(path, what):
    if not os.path.isfile(path):
        print(f"{what}不存在：{path}")
        sys.exit(2)
    return json.load(open(path, encoding="utf-8"))


def gt_path_of(m):
    return os.path.join(m.get("dataset") or "", "annotations", "instances_test.json")


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def ft_preds(eval_dir, m, label):
    p = preds_cache_path(eval_dir, "fine_tuned")
    key = (m.get("cache_keys") or {}).get("fine_tuned")
    got = read_cache_key(p)
    if key and got != key:
        print(f"{label}预测缓存指纹 {got} 与评测记录 {key} 不一致（拒绝用错模型的预测）")
        sys.exit(2)
    preds = load_preds_cache(p, key) if key else load_preds_cache(p, None)
    if not preds:
        print(f"{label}缺少微调模型预测缓存：{p}")
        sys.exit(2)
    return preds


def slice_delta(slices, name):
    row = next((s for s in slices.get("slices", []) if s.get("slice") == name), None)
    return (row or {}).get("delta")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval-direct", required=True, help="定向组 eval.coco-map 版本目录")
    ap.add_argument("--eval-random", required=True, help="随机组 eval.coco-map 版本目录")
    ap.add_argument("--slices-direct", required=True, help="定向组 eval.slices 版本目录")
    ap.add_argument("--slices-random", required=True, help="随机组 eval.slices 版本目录")
    ap.add_argument("--target-slice", default="small", help="目标切片（默认 small，与业务 OKR 一致）")
    ap.add_argument("--boot", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    t0 = time.time()

    m_d = load_json(os.path.join(args.eval_direct, "coco_metrics.json"), "定向组评测")
    m_r = load_json(os.path.join(args.eval_random, "coco_metrics.json"), "随机组评测")
    s_d = load_json(os.path.join(args.slices_direct, "slices.json"), "定向组切片")
    s_r = load_json(os.path.join(args.slices_random, "slices.json"), "随机组切片")

    gd, gr = gt_path_of(m_d), gt_path_of(m_r)
    for g in (gd, gr):
        if not os.path.isfile(g):
            print(f"评测记录的测试集已不可用：{g}")
            sys.exit(2)
    same_test = sha1(gd) == sha1(gr)
    if not same_test:
        print("定向组与随机组的测试集不是同一份（instances_test.json 内容不同），无法配对比较")
        sys.exit(2)

    preds_d = ft_preds(args.eval_direct, m_d, "定向组")
    preds_r = ft_preds(args.eval_random, m_r, "随机组")

    from pycocotools.coco import COCO

    with quiet():
        coco_gt = COCO(gd)
    tgt = args.target_slice
    specs = compute_slices(coco_gt, os.path.join(m_d.get("dataset") or "", "images"), [tgt])

    def paired(spec=None):
        kw = {}
        if spec:
            kw = {"sub_ids": spec.get("img_ids"), "cat_ids": spec.get("cat_ids"), "area_rng": spec.get("area")}
        ci = bootstrap_ci(coco_gt, preds_d, preds_r, n_boot=args.boot, seed=args.seed, **kw)
        if not ci:
            return None
        return {"direct_mAP50": ci["point"]["ft"], "random_mAP50": ci["point"]["pt"], "diff": ci["point"]["delta"],
                "ci": ci["mAP50"]["delta"], "n_boot": ci["n_boot"], "n_images": ci["n_images"], "engine": ci["engine"]}

    overall = paired()
    target = paired(specs.get(tgt)) if specs.get(tgt) else None

    def verdict_of(x):
        if not x or not x.get("ci"):
            return "insufficient"
        lo, hi = x["ci"]
        return "better" if lo > 0 else "worse" if hi < 0 else "nodiff"

    v_all, v_tgt = verdict_of(overall), verdict_of(target)
    zh = {"better": "定向显著优于随机", "worse": "随机显著优于定向", "nodiff": "无显著差异", "insufficient": "样本不足"}
    conclusion = f"目标切片 {tgt}：{zh[v_tgt]}；整体：{zh[v_all]}"
    report = {
        "task": "定向组 vs 随机组比较（同测试集 · 按图像配对 bootstrap）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target_slice": tgt,
        "same_test_set": same_test,
        "overall": overall,
        "target": target,
        "verdict_overall": v_all,
        "verdict_target": v_tgt,
        "targeted_effective": v_tgt == "better",
        "vs_baseline": {  # 两组各自相对第一轮基线的 Δ（来自各自评测与切片）
            "direct_delta": (m_d.get("delta") or {}).get("mAP50"), "random_delta": (m_r.get("delta") or {}).get("mAP50"),
            "direct_target_delta": slice_delta(s_d, tgt), "random_target_delta": slice_delta(s_r, tgt),
            "baseline": m_d.get("baseline"),
        },
        "conclusion": conclusion,
        "inputs": {"eval_direct": os.path.abspath(args.eval_direct), "eval_random": os.path.abspath(args.eval_random),
                   "slices_direct": os.path.abspath(args.slices_direct), "slices_random": os.path.abspath(args.slices_random)},
        "cost": {"elapsedMs": int((time.time() - t0) * 1000)},
    }
    write_json_atomic(args.out, report)
    print(f"定向 vs 随机：{conclusion}")
    for name, x in (("整体", overall), (f"目标切片 {tgt}", target)):
        if x:
            print(f"  {name}：定向 {x['direct_mAP50']} vs 随机 {x['random_mAP50']}，差值 {x['diff']:+.4f}，95% CI [{x['ci'][0]:+.4f}, {x['ci'][1]:+.4f}]")


if __name__ == "__main__":
    main()
