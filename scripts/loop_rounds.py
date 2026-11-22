#!/usr/bin/env python3
"""轮次看板：以一次门禁（eval.regression 版本）为终点，反查本轮实际参与训练的数据集与权重，记录一轮。

第一档修复：
- 不再读实时目录：门禁报告记录了它判定的评测/切片/需求单快照路径与权重路径；
- 训练数据集取自权重旁的 train_report.json（训练时真实使用的数据集目录），再读该目录的 build_report.json，
  因此扩展集（+300 难例）不会再被记成基础集（1500 图全量）；
- 幂等：以（评测指纹）为键，同一次评测的门禁重复执行只覆盖该轮，不新增轮次；
- 版本标签取自 SDC_LINEAGE 血缘文件（门禁 → 评测 → 权重/数据集的 vN）。
"""
import argparse
import json
import os
import sys
import time

from _common import normalize_input_dirs, write_json_atomic


def load(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_entry(entries, pred):
    for e in entries or []:
        if pred(e):
            return e
        hit = find_entry(e.get("upstream"), pred)
        if hit:
            return hit
    return None


def tag(e):
    if not e:
        return None
    v = f"v{e.get('version')}" if e.get("version") else "—"
    return f"{e.get('key')}={v}" + (f"（经 {e['via']}）" if e.get("via") else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate-dir", required=True, help="eval.regression 的版本目录（含 regression.json）")
    ap.add_argument("--prev", default="", help="上一版 loop.rounds 目录（含 rounds.json）")
    ap.add_argument("--out", required=True)
    args = normalize_input_dirs(ap.parse_args())

    gate = load(os.path.join(args.gate_dir, "regression.json"))
    if not gate or "rules" not in gate:
        print(f"缺少门禁结果：{args.gate_dir}/regression.json")
        sys.exit(2)
    if not gate.get("metrics_sha1"):
        print("门禁结果早于版本绑定（没有 metrics_sha1），无法确定本轮评测——请先按新链路重跑评测与门禁")
        sys.exit(2)
    metrics = load(gate.get("metrics") or "") or {}
    slices = load(gate.get("slices") or "") if gate.get("slices") else {}
    shift = load(gate.get("shift") or "") if gate.get("shift") else {}
    if shift:
        slices = dict(slices or {})
        slices["slices"] = list((slices or {}).get("slices") or []) + list(shift.get("slices") or [])
    req = load(gate.get("requirement") or "") if gate.get("requirement") else {}

    weights = gate.get("weights") or ""
    train_rep_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(weights)))), "train_report.json") if weights else ""
    train = load(train_rep_path) or {}
    train_ds = train.get("dataset") or ""
    build = load(os.path.join(train_ds, "build_report.json")) if train_ds else None
    build = build or {}
    test_build = load(os.path.join(gate.get("dataset") or "", "build_report.json")) or {}

    lineage = load(os.environ.get("SDC_LINEAGE", "")) or {}
    li = lineage.get("inputs") or []
    w_entry = find_entry(li, lambda e: e.get("node") == "train.yolo-ft")
    train_ds_entry = None
    if w_entry:
        cands = [u for u in (w_entry.get("upstream") or []) if u.get("role") == "dataset" or u.get("key") in ("dataset", "ext", "extrand", "lakehouse")]
        train_ds_entry = next((u for u in cands if u.get("key") != "dataset"), None) or next(iter(cands), None)
    eval_entry = find_entry(li, lambda e: e.get("node") == "eval.coco-map")

    rows = (slices or {}).get("slices") or []
    tname = gate.get("target_slice") or (req or {}).get("target_slice") or ""
    target = next((r for r in rows if r.get("slice") == tname), None) if tname else None
    ft = next((r for r in metrics.get("results", []) if r.get("label") == "fine_tuned"), {})
    pt = next((r for r in metrics.get("results", []) if r.get("label") == "pretrained"), {})
    key = gate.get("metrics_sha1")

    rec = {
        "round": 0,
        "key": key,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "gate_run": os.environ.get("SDC_RUN_ID", ""),
        "train_dataset": {
            "label": tag(train_ds_entry),
            "path": train_ds,
            "images": build.get("images"),
            "train": (build.get("train") or {}).get("images"),
            "val": (build.get("val") or {}).get("images"),
            "test": (build.get("test") or {}).get("images"),
            "mode": build.get("mode", "build"),
            "added": build.get("added", 0),
            "add_pool": os.path.basename(build.get("add_pool") or "") or None,
            "test_ids_hash": build.get("test_ids_hash"),
        },
        "test_set": {"images": metrics.get("images"), "test_ids_hash": test_build.get("test_ids_hash")},
        "baseline": metrics.get("baseline") or {"kind": "pretrained"},
        "weights": {"label": tag(w_entry), "path": weights},
        "train": {
            "epochs": train.get("epochs_requested", train.get("epochs")),
            "epochs_ran": train.get("epochs_ran"),
            "best_epoch": train.get("best_epoch"),
            "lr0": train.get("lr0"),
            "imgsz": train.get("imgsz"),
            "freeze": train.get("freeze"),
            "mAP50_val": (train.get("metrics") or {}).get("mAP50"),
            "val_source": train.get("val_source"),
        },
        "eval": {
            "label": tag(eval_entry),
            "mAP50_ft": ft.get("mAP50"),
            "mAP50_pt": pt.get("mAP50"),
            "delta": (metrics.get("delta") or {}).get("mAP50"),
            "delta_ci": ((metrics.get("delta_ci") or {}).get("mAP50") or {}).get("delta"),
            "ci_method": gate.get("ci_method"),
        },
        "target_slice": {
            "slice": tname or None,
            "from": gate.get("target_from") or None,
            "delta": target and target.get("delta"),
            "delta_ci": target and target.get("delta_ci"),
            "mAP50_ft": target and target.get("mAP50_ft"),
        },
        "gate": {"passed": gate.get("passed"), "status": gate.get("status", ""),
                 "failed_rules": [r.get("rule") for r in gate.get("rules", []) if not r.get("passed") and not r.get("skipped")]},
    }

    history = []
    if args.prev and os.path.isdir(args.prev):
        history = (load(os.path.join(args.prev, "rounds.json")) or {}).get("rounds", [])
    # 只保留带 key 的（新口径）轮次；旧口径记录会把扩展模型挂在基础集上，不再沿用
    legacy = [r for r in history if not r.get("key")]
    history = [r for r in history if r.get("key")]
    idx = next((i for i, r in enumerate(history) if r.get("key") == key), None)
    if idx is None:
        rec["round"] = (history[-1]["round"] + 1) if history else 1
        history.append(rec)
        action = "新增"
    else:
        rec["round"] = history[idx]["round"]
        history[idx] = rec
        action = "覆盖（同一次评测重复执行）"
    td = rec["train_dataset"]
    out = {
        "task": "闭环轮次看板",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "rounds": history,
        "dropped_legacy": len(legacy),
        "headline": (f"第 {rec['round']} 轮（{action}）：训练集 {td.get('label') or '—'}（{td.get('images') or '—'} 图"
                     f"{'，+' + str(td.get('added')) + ' 张' if td.get('added') else ''}），整体 Δ={rec['eval']['delta']}，"
                     f"目标切片 {rec['target_slice']['slice'] or '—'} Δ={rec['target_slice']['delta']}，门禁 {rec['gate']['status'] or '—'}"),
    }
    write_json_atomic(args.out, out)
    print(out["headline"])
    if legacy:
        print(f"已丢弃 {len(legacy)} 条旧口径轮次记录（无评测指纹，可能把扩展模型挂在基础集上）")
    print(f"写入 {args.out}（{len(history)} 轮）")


if __name__ == "__main__":
    main()
