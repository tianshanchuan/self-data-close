#!/usr/bin/env python3
"""发布（冠军/挑战者）：门禁通过的挑战者权重晋升为当前冠军，写 champion.json 并追加发布历史。

- 服务端前置条件已保证所选门禁版本判定为「通过」；本脚本再核一次（双保险）；
- champion.json 是下一轮 eval.coco-map 的默认基线（「挑战者 vs 冠军」），从而第二轮起比较对象正确；
- 历史 history.jsonl 跨版本累积：谁、何时、凭哪次门禁/评测晋升，上一任冠军是谁。
"""
import argparse
import json
import os
import shutil
import sys
import time

from _common import normalize_input_dirs, write_json_atomic, write_jsonl_atomic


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate-dir", required=True)
    ap.add_argument("--prev", default="", help="上一版 release 目录（含 champion.json / history.jsonl）")
    ap.add_argument("--out-dir", required=True)
    args = normalize_input_dirs(ap.parse_args())

    gate = load(os.path.join(args.gate_dir, "regression.json"))
    if not gate:
        print(f"缺少门禁结果：{args.gate_dir}/regression.json")
        sys.exit(2)
    if not gate.get("passed"):
        print("门禁未通过，拒绝发布（服务端前置条件本应已拦截）")
        sys.exit(2)
    weights = gate.get("weights") or ""
    if not weights or not os.path.isfile(weights):
        print(f"门禁记录的权重不可用：{weights}")
        sys.exit(2)

    lineage = load(os.environ.get("SDC_LINEAGE", "")) or {}
    w_entry = find_entry(lineage.get("inputs"), lambda e: e.get("node") == "train.yolo-ft")
    prev = load(os.path.join(args.prev, "champion.json")) if args.prev else None
    history = []
    if args.prev and os.path.isfile(os.path.join(args.prev, "history.jsonl")):
        with open(os.path.join(args.prev, "history.jsonl"), encoding="utf-8") as f:
            history = [json.loads(x) for x in f if x.strip()]

    os.makedirs(args.out_dir, exist_ok=True)
    # 冠军权重随发布资产一起快照（上游训练产物被清理后，冠军仍可复现）
    dst = os.path.join(args.out_dir, "champion.pt")
    shutil.copyfile(weights, dst)
    champ = {
        "task": "发布：当前冠军模型",
        "promotedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "weights": os.path.abspath(dst),
        "source_weights": weights,
        "weights_label": (f"train.yolo-ft v{w_entry.get('version')}" if w_entry else None),
        "gate_run": os.path.basename(os.path.normpath(args.gate_dir)),
        "eval_run": gate.get("eval_run"),
        "metrics_sha1": gate.get("metrics_sha1"),
        "dataset": gate.get("dataset"),
        "delta": gate.get("delta"),
        "delta_ci": gate.get("delta_ci"),
        "target_slice": gate.get("target_slice"),
        "rules": gate.get("rules"),
        "previous": {k: (prev or {}).get(k) for k in ("weights_label", "promotedAt", "source_weights")} if prev else None,
        "run_id": os.environ.get("SDC_RUN_ID", ""),
    }
    write_json_atomic(os.path.join(args.out_dir, "champion.json"), champ)
    history.append({k: champ[k] for k in ("promotedAt", "weights_label", "source_weights", "eval_run", "delta", "delta_ci", "target_slice", "run_id")})
    write_jsonl_atomic(os.path.join(args.out_dir, "history.jsonl"), history)
    print(f"发布完成：{champ['weights_label'] or weights} 成为当前冠军（第 {len(history)} 次发布；上一任 {((prev or {}).get('weights_label')) or '预训练 yolov8n'}）")


if __name__ == "__main__":
    main()
