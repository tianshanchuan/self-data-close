#!/usr/bin/env python3
"""回归门禁（真实模型）：读 COCO 评测结果（含 bootstrap CI）与切片评测，判定能否放量。

规则（硬门禁）：
1. 整体非劣性：ΔmAP50 的 95% CI 下界 ≥ -margin_overall（默认 0.01）→ 通过；
   若没有 CI（--boot 0），退化为点估计 Δ ≥ -margin_overall，并在报告标注「无 CI」。
2. 目标切片提升：slices.json 里目标切片的 Δ CI 下界 > 0 → 通过；
   切片样本不足（n_gt < min_n_gt）标记 insufficient，不判定通过（门禁整体记 fail）。
3. 其它切片不退化：任一非目标切片点估计 Δ ≥ -margin_other（默认 0.03），否则 fail。
所有判定写入 regression.json；失败时退出码 1（阻断发布）。

兼容：没有 slices.json / 没有目标切片时，只执行规则 1，并在报告标注 skip 原因。
"""
import argparse
import json
import os
import sys
import time

from _common import write_json_atomic


def load_json(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--metrics", default="", help="eval/coco_metrics.json（默认取 --out 同目录）")
    ap.add_argument("--slices", default="", help="eval/slices.json（可选）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--target-slice", default="", help="目标切片名（如 small/crowded）；空=跳过切片规则")
    ap.add_argument("--margin-overall", type=float, default=0.01)
    ap.add_argument("--margin-other", type=float, default=0.03)
    ap.add_argument("--min-n-gt", type=int, default=20)
    args = ap.parse_args()

    out_dir = os.path.dirname(os.path.abspath(args.out))
    metrics_path = args.metrics or os.path.join(out_dir, "coco_metrics.json")
    slices_path = args.slices or os.path.join(out_dir, "slices.json")
    metrics = load_json(metrics_path)
    if not metrics:
        print(f"缺少评测结果：{metrics_path}（先跑「COCO 真实 mAP 评测」）")
        sys.exit(1)
    slices = load_json(slices_path)

    delta = (metrics.get("delta") or {}).get("mAP50")
    ci = ((metrics.get("delta_ci") or {}).get("mAP50") or {}).get("delta")
    rules = []

    if delta is None:
        rules.append({"rule": "overall", "passed": False, "detail": "评测结果缺少 ΔmAP50（只评了基线？）"})
    elif ci:
        ok = ci[0] >= -args.margin_overall
        rules.append({
            "rule": "overall-non-inferiority", "passed": bool(ok),
            "detail": f"ΔmAP50={delta:+.4f}，95% CI [{ci[0]:+.4f}, {ci[1]:+.4f}]，CI 下界 {'≥' if ok else '<'} -{args.margin_overall}",
        })
    else:
        ok = delta >= -args.margin_overall
        rules.append({
            "rule": "overall-point", "passed": bool(ok),
            "detail": f"ΔmAP50={delta:+.4f}（未计算 CI），点估计 {'≥' if ok else '<'} -{args.margin_overall}",
        })

    target = None
    if args.target_slice and slices:
        rows = slices.get("slices") or []
        target = next((r for r in rows if r.get("slice") == args.target_slice), None)
        if not target:
            rules.append({"rule": "target-slice", "passed": False, "detail": f"切片结果里没有 {args.target_slice}（改目标切片或先跑切片评测）"})
        elif target.get("insufficient"):
            rules.append({"rule": "target-slice", "passed": False, "insufficient": True,
                          "detail": f"目标切片 {args.target_slice} 样本不足（n_gt={target.get('n_gt')} < {args.min_n_gt}），无法给出显著性结论"})
        else:
            tci = target.get("delta_ci")
            tdelta = target.get("delta")
            if tci and tdelta is not None:
                ok = tci[0] > 0
                rules.append({"rule": "target-slice", "passed": bool(ok),
                              "detail": f"{args.target_slice} Δ={tdelta:+.4f}，95% CI [{tci[0]:+.4f}, {tci[1]:+.4f}]，CI 下界 {'>' if ok else '≤'} 0"})
            else:
                rules.append({"rule": "target-slice", "passed": False, "insufficient": True,
                              "detail": f"{args.target_slice} 未计算 CI（--boot 0），无法判定显著提升"})
        others = [r for r in rows if r.get("slice") not in ("all", args.target_slice) and not r.get("insufficient") and r.get("delta") is not None]
        bad = [r for r in others if r["delta"] < -args.margin_other]
        rules.append({
            "rule": "other-slices", "passed": not bad,
            "detail": "其它切片无超阈退化" if not bad else "退化切片：" + ", ".join(f"{r['slice']}({r['delta']:+.3f})" for r in bad),
        })
    else:
        rules.append({"rule": "target-slice", "passed": True, "skipped": True,
                      "detail": "未指定目标切片或缺少 slices.json，跳过切片规则"})

    passed = all(r["passed"] for r in rules)
    report = {
        "task": "回归门禁（真实 COCO 模型 + 切片）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "metrics": os.path.relpath(os.path.abspath(metrics_path), os.path.dirname(os.path.abspath(sys.argv[0]))),
        "slices": os.path.relpath(os.path.abspath(slices_path), os.path.dirname(os.path.abspath(sys.argv[0]))) if slices else "",
        "delta": delta,
        "delta_ci": ci,
        "target_slice": args.target_slice,
        "rules": rules,
        "threshold": {"overall": args.margin_overall, "otherSlice": args.margin_other},
        "status": "通过" if passed else "不通过",
        "passed": passed,
        "slices_table": (slices or {}).get("slices", []),
    }
    write_json_atomic(args.out, report)
    for r in rules:
        flag = "PASS" if r["passed"] else ("SKIP" if r.get("skipped") else "FAIL")
        print(f"[{flag}] {r['rule']}：{r['detail']}")
    print(f"门禁结论：{report['status']}")
    print(f"已写入 {args.out}")
    if not passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
