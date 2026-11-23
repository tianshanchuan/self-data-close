#!/usr/bin/env python3
"""回流：坏例台账（ledger）与数据需求单（requirement）——两个子命令各写各的目录。

ledger：
  输入 eval.slices 的版本目录（slices.json + badcases.jsonl）与上一版台账（可选）；
  按 image_id 合并去重、累积命中次数，记录首次/最近出现的评测、所属弱切片；
  只收 COCO 图像坏例（仿真坏例属于驾驶/机械臂域，不混入）。
requirement：
  输入台账版本 + 切片评测版本；目标切片 = 参数 > 最弱切片（Δ 最负、样本充足）；
  输出需求单：目标切片、挖掘规则、需补数量、关联坏例、验收指标，作为 mine.hard 与门禁的输入。
"""
import argparse
import json
import os
import sys
import time

from _common import CROWDED_MIN_GT, LOWLIGHT_MAX_V, normalize_input_dirs, write_json_atomic, write_jsonl_atomic

RULES = {
    "small": "GT 面积 <32²（小目标）",
    "medium": "GT 面积 32²–96²（中目标）",
    "large": "GT 面积 ≥96²（大目标）",
    "crowded": f"每图 GT 框 ≥{CROWDED_MIN_GT}（遮挡/密集）",
    "low_light": f"图像 V 通道均值 <{LOWLIGHT_MAX_V}（低光照）",
    "kitchen": "厨房/餐具类别组",
    "traffic": "交通类别组",
    "shift:low_light": "域偏移·低光照：在退化候选图上按模型不确定性挖掘，补数图施加同样退化",
    "shift:fog": "域偏移·雾：在退化候选图上按模型不确定性挖掘，补数图施加同样退化",
    "shift:motion_blur": "域偏移·运动模糊：在退化候选图上按模型不确定性挖掘，补数图施加同样退化",
    "shift:jpeg": "域偏移·压缩伪影：在退化候选图上按模型不确定性挖掘，补数图施加同样退化",
}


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


def load_json(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def cmd_ledger(args):
    sl = load_json(os.path.join(args.slices_dir, "slices.json"))
    if not sl:
        print(f"缺少切片评测结果：{args.slices_dir}/slices.json")
        sys.exit(2)
    bad = load_jsonl(os.path.join(args.slices_dir, "badcases.jsonl"))
    src = sl.get("source_eval_run") or sl.get("source_metrics_sha1") or ""
    hist = {}
    if args.prev and os.path.isdir(args.prev):
        for r in load_jsonl(os.path.join(args.prev, "ledger.jsonl")):
            hist[str(r.get("image_id"))] = r
    seen_src = set()
    if args.prev and os.path.isdir(args.prev):
        rep = load_json(os.path.join(args.prev, "ledger_report.json")) or {}
        seen_src = set(rep.get("sources_merged") or [])
    if src and src in seen_src:
        print(f"该切片评测（{src}）已合并进上一版台账，本次只重写不重复累积")
    new_rows = repeat_rows = 0
    for r in bad:
        k = str(r.get("image_id"))
        e = hist.get(k)
        if e is None:
            e = {"image_id": r.get("image_id"), "file_name": r.get("file_name", ""), "slices": [], "hits": 0,
                 "first_seen": src, "last_seen": src, "missed": 0, "fp": 0, "confused": 0, "worst_class": None}
            hist[k] = e
            new_rows += 1
        else:
            repeat_rows += 1
        if not (src and src in seen_src):
            e["hits"] = int(e.get("hits") or 0) + 1
        e["last_seen"] = src
        e["slices"] = sorted(set(e.get("slices") or []) | set(r.get("slice") or []))
        for f in ("missed", "fp", "confused"):
            e[f] = max(int(e.get(f) or 0), int(r.get(f) or 0))
        e["worst_class"] = r.get("worst_class") or e.get("worst_class")
    ledger = sorted(hist.values(), key=lambda x: (-(x.get("hits") or 0), -(x.get("missed") or 0)))
    os.makedirs(args.out_dir, exist_ok=True)
    write_jsonl_atomic(os.path.join(args.out_dir, "ledger.jsonl"), ledger)
    weak = [r for r in (sl.get("slices") or []) if r["slice"] != "all" and r.get("delta") is not None and not r.get("insufficient")]
    weak.sort(key=lambda r: r["delta"])
    report = {
        "task": "坏例台账（累积）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": src,
        "sources_merged": sorted(seen_src | ({src} if src else set())),
        "badcase_eval": len(bad),
        "new_rows": new_rows,
        "repeat_rows": repeat_rows,
        "ledger": len(ledger),
        "weak_slices": [{"slice": r["slice"], "delta": r["delta"], "delta_ci": r.get("delta_ci"), "n_gt": r["n_gt"]} for r in weak[:5]],
    }
    write_json_atomic(os.path.join(args.out_dir, "ledger_report.json"), report)
    print(f"台账累计 {len(ledger)} 条（本轮坏例 {len(bad)}：新增 {new_rows}、复现 {repeat_rows}）")


def cmd_requirement(args):
    sl = load_json(os.path.join(args.slices_dir, "slices.json"))
    ledger = load_jsonl(os.path.join(args.ledger_dir, "ledger.jsonl"))
    if not sl:
        print(f"缺少切片评测结果：{args.slices_dir}/slices.json")
        sys.exit(2)
    rows = {r["slice"]: r for r in (sl.get("slices") or [])}
    shift = load_json(os.path.join(args.shift_dir, "shift.json")) if args.shift_dir else None
    if shift:
        if shift.get("source_metrics_sha1") != sl.get("source_metrics_sha1"):
            print("⚠ 域偏移评测与切片评测不是同一次评测，需求单忽略域偏移切片")
        else:
            for r in shift.get("slices") or []:
                rows[r["slice"]] = r
    weak = [r for r in rows.values() if r["slice"] != "all" and r.get("delta") is not None and not r.get("insufficient")]
    weak.sort(key=lambda r: r["delta"])
    # B6：自动选目标切片时，优先选「台账里有坏例」的弱切片（Δ<0），让需求对准真实回流坏例；
    # 都没有坏例支撑时才退回最弱切片（多为合成退化 shift:*），并在需求单里标明来源
    def _related(sname):
        return sum(1 for r in ledger if sname in (r.get("slices") or []))
    backed = [r for r in weak if r["delta"] < 0 and _related(r["slice"]) > 0]
    target_from = "参数" if args.target_slice else ("有坏例支撑的最弱切片" if backed else "最弱切片（台账无对应坏例）")
    target = args.target_slice or ((backed or weak)[0]["slice"] if (backed or weak) else "")
    if args.target_slice and args.target_slice not in rows:
        print(f"目标切片 {args.target_slice} 不在切片评测结果里（可选：{', '.join(k for k in rows if k != 'all')}）")
        sys.exit(2)
    t = rows.get(target) or {}
    related = [r for r in ledger if target and target in (r.get("slices") or [])]
    req = {
        "task": "数据需求单",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target_slice": target,
        "target_from": target_from,
        "synthetic_only": bool(target) and len(related) == 0,
        "target_rule": RULES.get(target, "按最弱切片挖掘"),
        "degrade": ({"kind": t.get("kind"), "severity": t.get("severity", 3)} if target.startswith("shift:") else None),
        "baseline": {"delta": t.get("delta"), "delta_ci": t.get("delta_ci"), "n_gt": t.get("n_gt"), "mAP50_ft": t.get("mAP50_ft")},
        "need_items": args.added_n,
        "related_badcases": len(related),
        "badcase_total": len(ledger),
        "source_slices": sl.get("source_metrics_sha1", ""),
        # 血缘：这张需求单描述的是哪次评测里哪个模型的弱点（mine.hard 据此核对挖掘用的模型）
        "source_eval_run": sl.get("source_eval_run", ""),
        "source_weights": sl.get("weights", ""),
        "source_dataset": sl.get("dataset", ""),
        "source_shift": (shift or {}).get("source_metrics_sha1") if shift else None,
        "acceptance": {
            "gate": "eval.regression",
            "overall": f"ΔmAP50 CI 下界 ≥ -{args.margin_overall}（非劣性）",
            "target": f"{target} 的 Δ 95% CI 下界 > 0（显著提升）",
            "others": f"其它切片点估计 Δ ≥ -{args.margin_other}",
            "margin_overall": args.margin_overall,
            "margin_other": args.margin_other,
        },
        "next": "mine.hard 读取本需求单：按目标切片规则优先挖掘，不足再用不确定性补齐",
    }
    os.makedirs(args.out_dir, exist_ok=True)
    write_json_atomic(os.path.join(args.out_dir, "requirement.json"), req)
    print(f"需求单：目标切片 {target or '—'}（{req['target_from']}）· 需补 {args.added_n} 张 · 关联坏例 {len(related)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ledger")
    a.add_argument("--slices-dir", required=True)
    a.add_argument("--prev", default="")
    a.add_argument("--out-dir", required=True)
    b = sub.add_parser("requirement")
    b.add_argument("--ledger-dir", required=True)
    b.add_argument("--slices-dir", required=True)
    b.add_argument("--shift-dir", default="")
    b.add_argument("--target-slice", default="")
    b.add_argument("--added-n", type=int, default=300)
    b.add_argument("--margin-overall", type=float, default=0.01, help="验收标准：整体 ΔmAP50 CI 下界允许回退")
    b.add_argument("--margin-other", type=float, default=0.03, help="验收标准：其它切片点估计允许回退")
    b.add_argument("--out-dir", required=True)
    args = normalize_input_dirs(ap.parse_args())
    (cmd_ledger if args.cmd == "ledger" else cmd_requirement)(args)


if __name__ == "__main__":
    main()
