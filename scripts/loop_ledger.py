#!/usr/bin/env python3
"""回流：坏例台账 + 数据需求单。

- 坏例台账（D1）：汇总 eval/badcases.jsonl 与 sim/*_bad_cases.jsonl，按 image_id 去重合并，
  记录来源、切片、命中次数；输出 ledger.jsonl + ledger_report.json。
- 数据需求单（D2）：基于台账与切片评测（eval/slices.json）生成需求：目标切片、需补数量、
  挖掘规则、验收指标（门禁规则），作为 mine.hard 的输入。
"""
import argparse
import json
import os
import time

from _common import write_json_atomic, write_jsonl_atomic


def load_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    except (OSError, ValueError):
        pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval-dir", required=True)
    ap.add_argument("--sim-dir", default="", help="artifacts/sim（含 *_bad_cases.jsonl）")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--ledger", default="", help="已有台账（追加模式）")
    ap.add_argument("--target-slice", default="", help="指定目标切片（默认取 Δ 最负的切片）")
    ap.add_argument("--added-n", type=int, default=300)
    args = ap.parse_args()

    t0 = time.time()
    bad = load_jsonl(os.path.join(args.eval_dir, "badcases.jsonl"))
    sim = []
    if args.sim_dir and os.path.isdir(args.sim_dir):
        for f in sorted(os.listdir(args.sim_dir)):
            if f.endswith("_bad_cases.jsonl"):
                for r in load_jsonl(os.path.join(args.sim_dir, f)):
                    r["_sim_source"] = f
                    sim.append(r)
    merged = {}
    for r in bad:
        k = r.get("image_id")
        if k is None:
            continue
        e = merged.setdefault(k, {
            "image_id": k, "file_name": r.get("file_name", ""), "slices": set(), "sources": set(),
            "missed": r.get("missed", 0), "fp": r.get("fp", 0), "hits": 0,
        })
        e["slices"].update(r.get("slice") or [])
        e["sources"].add("eval.badcases")
        e["missed"] = max(e["missed"], r.get("missed", 0))
        e["fp"] = max(e["fp"], r.get("fp", 0))
        e["hits"] += 1
    for r in sim:
        k = r.get("image_id") or r.get("frame") or r.get("case_id")
        if k is None:
            continue
        e = merged.setdefault(k, {
            "image_id": k, "file_name": r.get("file_name", r.get("frame", "")), "slices": set(), "sources": set(),
            "missed": 0, "fp": 0, "hits": 0,
        })
        e["sources"].add(r.get("_sim_source", "sim"))
        e["hits"] += 1
    ledger = []
    for e in sorted(merged.values(), key=lambda x: -x["hits"]):
        e["slices"] = sorted(e["slices"])
        e["sources"] = sorted(e["sources"])
        ledger.append(e)
    # 追加历史台账（去重合并）
    if args.ledger and os.path.isfile(args.ledger):
        hist = {str(x.get("image_id")): x for x in load_jsonl(args.ledger)}
        for e in ledger:
            h = hist.get(str(e["image_id"]))
            if h:
                h["hits"] = h.get("hits", 0) + e["hits"]
                h["slices"] = sorted(set(h.get("slices") or []) | set(e["slices"]))
                h["sources"] = sorted(set(h.get("sources") or []) | set(e["sources"]))
        ledger = sorted(hist.values(), key=lambda x: -(x.get("hits") or 0))
    os.makedirs(args.out_dir, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out_dir, "ledger.jsonl"), ledger)

    # 切片汇总 → 需求单
    slices = {}
    sp = os.path.join(args.eval_dir, "slices.json")
    if os.path.isfile(sp):
        for r in json.load(open(sp, encoding="utf-8")).get("slices", []):
            slices[r["slice"]] = r
    weak = [r for r in slices.values() if r["slice"] not in ("all",) and r.get("delta") is not None and not r.get("insufficient")]
    weak.sort(key=lambda r: r["delta"])
    target = args.target_slice or (weak[0]["slice"] if weak else "")
    slice_rows = [r for r in ledger if target and target in (r.get("slices") or [])]
    rule_map = {
        "small": "GT 面积 <32² 的目标占比高（小目标）",
        "crowded": "每图 GT 框 ≥15（遮挡/密集）",
        "low_light": "图像 V 通道均值 <70（低光照）",
        "kitchen": "厨房/餐具类别组",
        "traffic": "交通类别组",
    }
    requirement = {
        "task": "数据需求单",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target_slice": target,
        "target_rule": rule_map.get(target, "按最弱切片挖掘"),
        "need_items": args.added_n,
        "related_badcases": len(slice_rows),
        "badcase_total": len(ledger),
        "acceptance": {
            "gate": "eval.regression",
            "overall": f"ΔmAP50 CI 下界 ≥ -0.01（非劣性）",
            "target": "目标切片 Δ 的 95% CI 下界 > 0（显著提升）",
            "others": "其它切片点估计 Δ ≥ -0.03",
        },
        "next": "mine.hard 按目标切片规则 + 不确定性挖掘",
    }
    write_json_atomic(os.path.join(args.out_dir, "requirement.json"), requirement)
    report = {
        "task": "回流：坏例台账 + 数据需求单",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "badcase_eval": len(bad),
        "badcase_sim": len(sim),
        "ledger": len(ledger),
        "weak_slices": [{"slice": r["slice"], "delta": r["delta"], "n_gt": r["n_gt"]} for r in weak[:5]],
        "requirement": requirement,
        "cost": {"elapsedMs": int((time.time() - t0) * 1000)},
    }
    write_json_atomic(os.path.join(args.out_dir, "loop_report.json"), report)
    print(f"台账 {len(ledger)} 条（坏例 {len(bad)} → 合并去重）· 目标切片 {target or '—'} · 需补 {args.added_n} 张")
    print(f"写入 {args.out_dir}")


if __name__ == "__main__":
    main()
