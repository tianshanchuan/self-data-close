#!/usr/bin/env python3
"""发布门禁（真实模型）：读「指定版本」的 COCO 评测与切片评测，判定能否放量。

输入（第一档修复：不再读实时目录）：
- --metrics：eval.coco-map 的版本目录（或其中的 coco_metrics.json）
- --slices：eval.slices 的版本目录（或 slices.json）；必须出自同一次评测（source_metrics_sha1 一致），否则拒绝判定
- --requirement：loop.requirement 的版本目录（可选）；--target-slice 为空时取需求单的目标切片

规则（硬门禁）：
1. 整体非劣性：ΔmAP50 的 95% CI 下界 ≥ -margin_overall；无 CI 时退化为点估计并标注；
2. 目标切片提升：目标切片 Δ 的 CI 下界 > 0；样本不足 / 无 CI 记为不通过（insufficient）；
3. 其它切片不退化：非目标切片点估计 Δ ≥ -margin_other。

退出码：0 通过；3 门禁不通过（运行成功、结果入账）；2 输入缺失或不一致（拒绝判定）。
"""
import argparse
import json
import os
import sys
import time

from _common import write_json_atomic
from _coco_shared import sha1_file


def resolve(path, name):
    if not path:
        return ""
    return os.path.join(path, name) if os.path.isdir(path) else path


def load_json(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--metrics", required=True)
    ap.add_argument("--slices", default="")
    ap.add_argument("--requirement", default="")
    ap.add_argument("--shift", default="", help="eval.shift 版本目录（可选）：域偏移切片 shift:<kind> 一并参与判定")
    ap.add_argument("--out", required=True)
    ap.add_argument("--target-slice", default="")
    ap.add_argument("--margin-overall", type=float, default=0.01)
    ap.add_argument("--margin-other", type=float, default=0.03)
    args = ap.parse_args()

    metrics_path = resolve(args.metrics, "coco_metrics.json")
    metrics = load_json(metrics_path)
    if not metrics:
        print(f"缺少评测结果：{metrics_path}")
        sys.exit(2)
    metrics_sha = sha1_file(metrics_path)
    slices_path = resolve(args.slices, "slices.json")
    slices = load_json(slices_path) if slices_path else None
    req_path = resolve(args.requirement, "requirement.json")
    req = load_json(req_path) if req_path else None

    # 血缘一致性：切片必须出自同一次评测
    if slices is not None:
        src = slices.get("source_metrics_sha1")
        if not src:
            print("切片结果早于版本绑定（没有 source_metrics_sha1），无法确认与评测是同一次——请先重跑切片评测")
            sys.exit(2)
        if src != metrics_sha:
            print(f"输入不一致：切片评测来自评测指纹 {src}，本次门禁的评测指纹为 {metrics_sha}。请选同一版本的评测与切片")
            sys.exit(2)

    shift_path = resolve(args.shift, "shift.json")
    shift = load_json(shift_path) if shift_path else None
    if shift is not None:
        if shift.get("source_metrics_sha1") != metrics_sha:
            print(f"⚠ 域偏移评测来自另一次评测（{shift.get('source_metrics_sha1')} ≠ {metrics_sha}），本次门禁忽略它")
            shift, shift_path = None, ""
    if shift is not None:
        slices = slices or {"slices": [{"slice": "all"}]}
        slices = dict(slices)
        slices["slices"] = list(slices.get("slices") or []) + list(shift.get("slices") or [])
    target_name = args.target_slice or ((req or {}).get("target_slice") or "")
    target_from = "参数" if args.target_slice else ("需求单" if target_name else "")
    delta = (metrics.get("delta") or {}).get("mAP50")
    dci = metrics.get("delta_ci") or {}
    ci = (dci.get("mAP50") or {}).get("delta")
    ci_method = (dci.get("delta") or {}).get("method", "percentile" if ci else "")
    rules = []
    if delta is None:
        rules.append({"rule": "overall", "passed": False, "detail": "评测结果缺少 ΔmAP50（只评了基线？）"})
    elif ci:
        ok = ci[0] >= -args.margin_overall
        rules.append({"rule": "overall-non-inferiority", "passed": bool(ok),
                      "detail": f"ΔmAP50={delta:+.4f}，95% CI [{ci[0]:+.4f}, {ci[1]:+.4f}]（{ci_method}），CI 下界 {'≥' if ok else '<'} -{args.margin_overall}"})
    else:
        ok = delta >= -args.margin_overall
        rules.append({"rule": "overall-point", "passed": bool(ok),
                      "detail": f"ΔmAP50={delta:+.4f}（未计算 CI），点估计 {'≥' if ok else '<'} -{args.margin_overall}"})

    rows = (slices or {}).get("slices") or []
    if target_name and slices:
        target = next((r for r in rows if r.get("slice") == target_name), None)
        if not target:
            rules.append({"rule": "target-slice", "passed": False, "detail": f"切片结果里没有 {target_name}"})
        elif target.get("insufficient"):
            rules.append({"rule": "target-slice", "passed": False, "insufficient": True,
                          "detail": f"目标切片 {target_name} 样本不足（n_gt={target.get('n_gt')}），无法给出显著性结论"})
        elif target.get("delta_ci") and target.get("delta") is not None:
            tci, td = target["delta_ci"], target["delta"]
            ok = tci[0] > 0
            rules.append({"rule": "target-slice", "passed": bool(ok),
                          "detail": f"{target_name} Δ={td:+.4f}，95% CI [{tci[0]:+.4f}, {tci[1]:+.4f}]，CI 下界 {'>' if ok else '≤'} 0"})
        else:
            rules.append({"rule": "target-slice", "passed": False, "insufficient": True, "detail": f"{target_name} 未计算 CI，无法判定显著提升"})
        others = [r for r in rows if r.get("slice") not in ("all", target_name) and not r.get("insufficient") and r.get("delta") is not None]
        bad = [r for r in others if r["delta"] < -args.margin_other]
        rules.append({"rule": "other-slices", "passed": not bad,
                      "detail": "其它切片无超阈退化" if not bad else "退化切片：" + ", ".join(f"{r['slice']}({r['delta']:+.3f})" for r in bad)})
    else:
        why = "未选切片评测版本" if not slices else "参数与需求单都没有目标切片"
        rules.append({"rule": "target-slice", "passed": True, "skipped": True, "detail": f"{why}，跳过切片规则"})

    # 需求单写明了验收标准：门禁阈值与它不一致时，判定结果对不上需求单（在报告里记录并提示）
    acc = (req or {}).get("acceptance") or {}
    threshold_note = ""
    if req and "margin_overall" in acc:
        diffs = []
        if abs(float(acc["margin_overall"]) - args.margin_overall) > 1e-12:
            diffs.append(f"整体 {args.margin_overall}（需求单 {acc['margin_overall']}）")
        if abs(float(acc.get("margin_other", args.margin_other)) - args.margin_other) > 1e-12:
            diffs.append(f"其它切片 {args.margin_other}（需求单 {acc.get('margin_other')}）")
        if diffs:
            threshold_note = "门禁阈值与需求单验收标准不一致：" + "；".join(diffs)
            print("⚠ " + threshold_note)
    elif req:
        threshold_note = "需求单没有记录数值化的验收标准（旧口径），无法核对门禁阈值"

    passed = all(r["passed"] for r in rules)
    ft = next((r for r in metrics.get("results", []) if r.get("label") == "fine_tuned"), {})
    report = {
        "task": "发布门禁（真实 COCO 模型 + 切片）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "metrics": metrics_path,
        "metrics_sha1": metrics_sha,
        "slices": slices_path if slices_path and os.path.isfile(slices_path) else "",
        "shift": shift_path if shift else "",
        "baseline": metrics.get("baseline") or {"kind": "pretrained"},
        "requirement": req_path if req else "",
        "eval_run": (metrics.get("inputs") or {}).get("run_id", ""),
        "dataset": metrics.get("dataset", ""),
        "weights": ft.get("weights", ""),
        "delta": delta,
        "delta_ci": ci,
        "ci_method": ci_method,
        "target_slice": target_name,
        "target_from": target_from,
        "rules": rules,
        "threshold": {"overall": args.margin_overall, "otherSlice": args.margin_other},
        "threshold_vs_requirement": threshold_note or "一致",
        "status": "通过" if passed else "不通过",
        "passed": passed,
        "slices_table": rows,
    }
    write_json_atomic(args.out, report)
    for r in rules:
        flag = "PASS" if r["passed"] else ("SKIP" if r.get("skipped") else "FAIL")
        print(f"[{flag}] {r['rule']}：{r['detail']}")
    print(f"门禁结论：{report['status']}（目标切片 {target_name or '—'}{'，来自' + target_from if target_from else ''}）")
    print(f"已写入 {args.out}")
    if not passed:
        sys.exit(3)


if __name__ == "__main__":
    main()
