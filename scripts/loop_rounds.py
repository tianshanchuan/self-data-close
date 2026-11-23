#!/usr/bin/env python3
"""轮次看板：以一次门禁（eval.regression 版本）为终点，反查本轮实际参与训练的数据集与权重，记录一轮。

第一档修复：
- 不再读实时目录：门禁报告记录了它判定的评测/切片/需求单快照路径与权重路径；
- 训练数据集取自权重旁的 train_report.json（训练时真实使用的数据集目录），再读该目录的 build_report.json，
  因此扩展集（+300 难例）不会再被记成基础集（1500 图全量）；
- 幂等：以（评测指纹）为键，同一次评测的门禁重复执行只覆盖该轮，不新增轮次；
- 版本标签取自 SDC_LINEAGE 血缘文件（门禁 → 评测 → 权重/数据集的 vN）。

轮次口径（第四档修复）：
- 「一轮」= 一组实验 =（训练集身份 train_ids.sha1 + 训练配方 + 基线），不是「一次评测」；
- 同一组实验重跑（换了权重文件、评测指纹不同）记为该轮的「复现」，不新增轮次；
- 训练预算（epochs / patience）不进实验键，但两次的「实际生效轮」best_epoch 不同则视为不同实验
  （早停在同一轮 = 实际训练过程相同，预算差异不影响产出的权重口径）；
- 历史轮次按同一口径重新归并、重新编号；每轮记录复现次数与复现是否一致（Δ 差 ≤ 1e-4）。
"""
import hashlib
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


RECIPE_KEYS = ("optimizer", "lr0", "freeze", "imgsz", "batch", "warmup_epochs", "seed", "classes_mode")


def train_report_of(weights):
    if not weights:
        return {}
    d = os.path.abspath(weights)
    for _ in range(4):
        d = os.path.dirname(d)
    return load(os.path.join(d, "train_report.json")) or {}


def experiment_of(weights, baseline):
    """实验身份：训练集（逐图清单哈希）+ 配方 + 实际生效轮 + 基线。缺训练报告时返回 None（不参与归并）。"""
    tr = train_report_of(weights)
    ids = (tr.get("train_ids") or {}).get("sha1")
    if not tr or not ids:
        return None
    recipe = {k: tr.get(k) for k in RECIPE_KEYS}
    base = baseline or {}
    base_id = base.get("source_weights") or base.get("weights") or base.get("kind") or "pretrained"
    raw = json.dumps({"train_ids": ids, "recipe": recipe, "best_epoch": tr.get("best_epoch"), "baseline": str(base_id)}, sort_keys=True)
    return {
        "key": hashlib.sha1(raw.encode()).hexdigest()[:16],
        "train_ids": ids,
        "recipe": recipe,
        "best_epoch": tr.get("best_epoch"),
        "budget": {"epochs": tr.get("epochs_requested", tr.get("epochs")), "patience": tr.get("patience")},
        "baseline": str(base_id),
    }


def replica_of(r):
    ev = r.get("eval") or {}
    return {"key": r.get("key"), "experiment": (r.get("experiment") or {}).get("key"), "ts": r.get("ts"), "gate_run": r.get("gate_run"), "weights": (r.get("weights") or {}).get("label"),
            "eval": ev.get("label"), "delta": ev.get("delta"), "delta_ci": ev.get("delta_ci"),
            "budget": ((r.get("experiment") or {}).get("budget"))}


def merge_rounds(entries):
    """按实验键归并：同一实验只保留第一次作为该轮主记录，后续作为复现；重新编号。"""
    out, by_exp = [], {}
    for r in entries:
        exp = r.get("experiment") or experiment_of((r.get("weights") or {}).get("path"), r.get("baseline"))
        r["experiment"] = exp
        ek = exp and exp["key"]
        if ek and ek in by_exp:
            host = by_exp[ek]
            reps = host.setdefault("replicas", [])
            if r.get("key") != host.get("key") and all(x.get("key") != r.get("key") for x in reps):
                reps.append(replica_of(r))
            elif r.get("key") == host.get("key"):
                # 同一次评测重复执行：以最新一次覆盖主记录（保留复现列表）
                keep = host.get("replicas", [])
                host.clear()
                host.update(r)
                host["replicas"] = keep
            continue
        r.setdefault("replicas", [])
        out.append(r)
        if ek:
            by_exp[ek] = r
    for i, r in enumerate(out, 1):
        r["round"] = i
        ds = [x.get("delta") for x in r.get("replicas") or [] if x.get("delta") is not None]
        main = (r.get("eval") or {}).get("delta")
        r["replica_count"] = len(r.get("replicas") or [])
        r["replicas_consistent"] = (all(abs(d - main) <= 1e-4 for d in ds) if (ds and main is not None) else None)
    return out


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

    rec["experiment"] = experiment_of(weights, rec["baseline"])
    history = []
    if args.prev and os.path.isdir(args.prev):
        history = (load(os.path.join(args.prev, "rounds.json")) or {}).get("rounds", [])
    # 只保留带 key 的（新口径）轮次；旧口径记录会把扩展模型挂在基础集上，不再沿用
    legacy = [r for r in history if not r.get("key")]
    history = [r for r in history if r.get("key")]
    # 历史里可能已经混有复现（旧口径按评测去重），先把主记录与已登记复现展开，再统一按实验归并
    # 复现列表每次都从主记录 + 新记录重新归并得出（复现本身没有完整记录，只保留摘要），这里先清空再重算
    flat = []
    old_reps = []
    for r in history:
        old_reps.extend(r.pop("replicas", None) or [])
        flat.append(r)
    before = len(history)
    same_eval = any(r.get("key") == key for r in flat)
    exp_key = (rec["experiment"] or {}).get("key")
    same_exp = next((r for r in flat if exp_key and (r.get("experiment") or experiment_of((r.get("weights") or {}).get("path"), r.get("baseline")) or {}).get("key") == exp_key), None)
    history = merge_rounds(flat + [rec])
    # 之前已登记的复现摘要并回所属轮次（按实验键），避免重算时丢失
    for x in old_reps:
        if any(x.get("key") == y.get("key") for h in history for y in (h.get("replicas") or [])) or any(x.get("key") == h.get("key") for h in history):
            continue
        hosts = [h for h in history if (h.get("experiment") or {}).get("key") and x.get("experiment") == h["experiment"]["key"]]
        if hosts:
            hosts[0].setdefault("replicas", []).append(x)
            hosts[0]["replica_count"] = len(hosts[0]["replicas"])
    host = next((r for r in history if r.get("key") == key or any(x.get("key") == key for x in r.get("replicas") or [])), None)
    rec_round = host["round"] if host else None
    if same_eval:
        action = "覆盖（同一次评测重复执行）"
    elif same_exp:
        action = f"复现（与第 {rec_round} 轮同一实验：同训练集、同配方、同基线）"
    else:
        action = "新增"
    merged_away = before + 1 - len(history) - (1 if (same_eval or same_exp) else 0)
    rec_view = host if host and host.get("key") == key else rec
    td = rec_view["train_dataset"]
    out = {
        "task": "闭环轮次看板",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "rounds": history,
        "dropped_legacy": len(legacy),
        "latest": {"round": rec_round, "action": action, "replica": bool(same_exp and not same_eval), "eval_key": key,
                   "experiment": exp_key, "delta": rec["eval"]["delta"]},
        "merged_history": max(0, merged_away),
        "experiments": len(history),
        "evaluations": len(history) + sum(r.get("replica_count") or 0 for r in history),
        "headline": (f"第 {rec_round} 轮（{action}）：训练集 {td.get('label') or '—'}（{td.get('images') or '—'} 图"
                     f"{'，+' + str(td.get('added')) + ' 张' if td.get('added') else ''}），整体 Δ={rec['eval']['delta']}，"
                     f"目标切片 {rec['target_slice']['slice'] or '—'} Δ={rec['target_slice']['delta']}，门禁 {rec['gate']['status'] or '—'}"),
    }
    write_json_atomic(args.out, out)
    print(out["headline"])
    print(f"轮次口径：{out['experiments']} 组实验 / {out['evaluations']} 次评测" + (f"；本次把历史里 {out['merged_history']} 条重复实验并入对应轮次" if out["merged_history"] else ""))
    for r in history:
        print(f"  第 {r['round']} 轮 · 训练集 {(r.get('train_dataset') or {}).get('label')} · Δ={(r.get('eval') or {}).get('delta')} · 复现 {r.get('replica_count') or 0} 次"
              + ("（一致）" if r.get("replicas_consistent") else "（不一致！）" if r.get("replicas_consistent") is False else ""))
    if legacy:
        print(f"已丢弃 {len(legacy)} 条旧口径轮次记录（无评测指纹，可能把扩展模型挂在基础集上）")
    print(f"写入 {args.out}（{len(history)} 轮）")


if __name__ == "__main__":
    main()
