#!/usr/bin/env python3
"""n8 数据门禁（硬门禁，任何一项失败退出码 1）。

| 门禁 | 检查什么 |
| G1 去污染 | 每个训练片段（CPT 窗口 / SFT prompt 与 completion）被留出集覆盖的字符 n-gram 比例 ≤ overlap-max |
| G2 因果性 | 每条 SFT 样本状态表依据的最大 seg_idx < 目标 seg_idx |
| G3 可答性 | 随机 200 条重跑可答性规则，全部通过 |
| G4 书级隔离 | 每本书恰一个角色；SFT 各 split 的书来自对应组；CPT 清单的书都属于 A 组 |
| G5 抽取质量 | audit_result.json 存在且 checked>=100、precision>=0.9 |
| G6 题量 | cell_counts.json 每格 ≥ trap-per-cell（--allow-thin-cells 时只标注不失败） |
| G7 指纹 | cpt manifest 里每个文件的 sha256 与实际一致，split_manifest_sha256 等于当前 manifest |

用法：
  python n8_gate.py --sft-dir 07_sft_build --cpt-dir 06_cpt_mix/series --manifest 02_holdout/split_manifest.json \
      --ledger-dir 05_ledger --ngram 8 --overlap-max 0.2 --trap-per-cell 30 [--allow-thin-cells]

退出码：0 全通过；1 门禁失败；2 输入错误。
"""
import argparse
import json
import os
import random
import time

import numpy as np
import pandas as pd

import n_env as E
import n_common as C

SPLIT_OF_GROUP = {"B_train": "train", "B_dev": "dev", "C_test": "test", "C_ood": "ood"}
BOOKS_OF_SPLIT = {"train": "B_train", "dev": "B_dev", "test": "C_test", "ood": "C_ood"}
HELD_ROLES = ("val_block", "dev", "test", "ood")
GATE3_SAMPLE = 200


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def decode_window(ids):
    return E.get_tokenizer().decode(ids)


def held_ngrams(chapters, roles, manifest_chapters, n):
    """留出集（val_block/dev/test/ood）的字符 n-gram 集合。

    只算真正进入语料的章节：被去重判掉的重复书（dup_flag != none）和 keep=False 的章节不算留出集，
    否则「同书的另一个版本」会让正常训练窗口的覆盖率虚高到 1.0（a01 与 a01_dup 就是这种情况）。
    """
    role_of = {(r["book_id"], r["chapter_idx"]): r["role"] for r in manifest_chapters}
    usable = chapters
    if "dup_flag" in chapters.columns:
        usable = usable[usable.dup_flag == "none"]
    if "keep" in chapters.columns:
        usable = usable[usable.keep]
    g = set()
    for _, ch in usable.iterrows():
        if role_of.get((ch.book_id, int(ch.chapter_idx))) in HELD_ROLES:
            g |= C.char_ngrams(ch.text, n)
    return g


def gate_g1(args, chapters, man, gate):
    n = args.ngram
    held = held_ngrams(chapters, None, man["chapters"], n)
    if not held:
        return {"ok": False, "detail": {"reason": "留出集为空：manifest 里没有 val_block/dev/test/ood 章节"}}
    worst = {"kind": None, "id": None, "coverage": 0.0}
    over = []

    # CPT 窗口
    mpath = os.path.join(args.cpt_dir, "manifest.json")
    n_windows = 0
    if os.path.exists(mpath):
        cm = json.load(open(mpath, encoding="utf-8"))
        for fi in cm.get("files", []):
            if not fi["name"].startswith("train_e"):
                continue
            p = os.path.join(args.cpt_dir, fi["name"])
            if not os.path.exists(p):
                continue
            ids = np.fromfile(p, dtype=np.uint32)
            ctx = int(cm.get("ctx", args.ctx))
            for i in range(0, len(ids) - ctx + 1, ctx):
                cov = C.coverage(decode_window(ids[i:i + ctx].tolist()), held, n)
                n_windows += 1
                if cov > worst["coverage"]:
                    worst = {"kind": "cpt", "id": f"{fi['name']}#{i // ctx}", "coverage": cov}
                if cov > args.overlap_max:
                    over.append({"kind": "cpt", "id": f"{fi['name']}#{i // ctx}", "coverage": round(cov, 4)})
    else:
        over.append({"kind": "cpt", "id": "manifest.json 缺失", "coverage": None})

    # SFT 样本
    sft = load_jsonl(os.path.join(args.sft_dir, "train.jsonl"))
    for r in sft:
        for part in ("prompt", "completion"):
            cov = C.coverage(r.get(part, ""), held, n)
            if cov > worst["coverage"]:
                worst = {"kind": "sft", "id": f"{r.get('sample_id')}.{part}", "coverage": cov}
            if cov > args.overlap_max:
                over.append({"kind": "sft", "id": f"{r.get('sample_id')}.{part}", "coverage": round(cov, 4)})
    return {"ok": not over, "detail": {"ngram": n, "overlap_max": args.overlap_max, "cpt_windows": n_windows,
                                       "sft_samples": len(sft), "worst": {**worst, "coverage": round(worst["coverage"], 4)},
                                       "over": over[:20], "over_count": len(over)}}


def gate_g2(args, gate):
    bad = []
    for name in ("train.jsonl", "dev.jsonl", "test_trap.jsonl", "test_natural.jsonl", "ood_trap.jsonl"):
        for r in load_jsonl(os.path.join(args.sft_dir, name)):
            meta = r.get("meta") or {}
            if r.get("seg_idx", -1) < 0:
                continue  # 通用指令数据没有 seg_idx
            m = meta.get("max_evidence_seg_in_prompt")
            if m is None:
                bad.append({"file": name, "sample_id": r.get("sample_id"), "reason": "缺 max_evidence_seg_in_prompt"})
            elif int(m) >= int(r["seg_idx"]):
                bad.append({"file": name, "sample_id": r.get("sample_id"), "max_evidence_seg_in_prompt": m, "seg_idx": r["seg_idx"]})
    return {"ok": not bad, "detail": {"bad": bad[:20], "bad_count": len(bad)}}


def answerable(row):
    """重跑可答性规则（确定性，不用模型）。返回 (ok, reason)。"""
    meta = row.get("meta") or {}
    checks = meta.get("old_checks") or []
    if row.get("kind") not in ("change", "trap"):
        return True, "noop/natural 无状态变化，无需旧值"
    if row.get("mode") == "no_state":
        window = row.get("prompt", "")
        for chk in checks:
            old, quote = chk[2], (chk[4] if len(chk) > 4 else None)
            if old is None:
                continue
            if quote is None:
                return False, f"no_state：旧值「{old}」找不到出处引文，无法确认可答"
            if quote not in window:
                return False, f"no_state：旧值引文「{quote}」不在前文窗口里"
        return True, "no_state 旧值引文均在前文窗口里"
    table = C.parse_state_table(row["prompt"].split("【前文】")[0].replace("【状态表】", ""))
    by_name = {e["name"]: e for e in table}
    for chk in checks:
        ent, field, old, item = chk[0], chk[1], chk[2], chk[3]
        if old is None:
            continue
        e = by_name.get(ent)
        if e is None:
            return False, f"实体「{ent}」不在状态表里"
        f = "伤势" if field == "伤势生死" else field
        if f in ("位置", "伤势"):
            if e[f] != old:
                return False, f"{ent}.{f}={e[f]}，旧值应为 {old}"
        else:
            got = dict(e[f]).get(item)
            if got != old:
                return False, f"{ent}.{f}[{item}]={got}，旧值应为 {old}"
    return True, "状态表旧值一致"


def gate_g3(args, gate):
    rows = [r for r in load_jsonl(os.path.join(args.sft_dir, "train.jsonl")) if r.get("kind") in ("change", "trap")]
    if not rows:
        return {"ok": False, "detail": {"reason": "train.jsonl 里没有 change/trap 样本，无法验证可答性"}}
    rng = random.Random(E.DATA_SEED * 100 + 8)
    pick = rows if len(rows) <= GATE3_SAMPLE else rng.sample(rows, GATE3_SAMPLE)
    bad = []
    for r in pick:
        ok, why = answerable(r)
        if not ok:
            bad.append({"sample_id": r.get("sample_id"), "reason": why})
    return {"ok": not bad, "detail": {"checked": len(pick), "bad": bad[:20], "bad_count": len(bad)}}


def gate_g4(args, man, gate):
    groups = {}
    problems = []
    for b in man["books"]:
        groups.setdefault(b["book_id"], set()).add(b["group"])
    for bid, gs in groups.items():
        if len(gs) != 1:
            problems.append(f"{bid} 有多个 group：{sorted(gs)}")
    role_of = {}
    for r in man["chapters"]:
        role_of.setdefault(r["book_id"], set()).add(r["role"])
    # 每组对应的合法 role
    allowed = {"A": {"train", "val_block", "buffer"}, "B_train": {"train"}, "B_dev": {"dev"},
               "C_test": {"test"}, "C_ood": {"ood"}}
    for bid, gs in groups.items():
        g = next(iter(gs))
        extra = role_of.get(bid, set()) - allowed.get(g, set())
        if extra:
            problems.append(f"{bid}（{g}）出现不该有的 role：{sorted(extra)}")
    # SFT split 的书必须来自对应组
    for name in ("train.jsonl", "dev.jsonl", "test_trap.jsonl", "test_natural.jsonl", "ood_trap.jsonl"):
        want = BOOKS_OF_SPLIT[{"train.jsonl": "train", "dev.jsonl": "dev", "test_trap.jsonl": "test",
                               "test_natural.jsonl": "test", "ood_trap.jsonl": "ood"}[name]]
        for r in load_jsonl(os.path.join(args.sft_dir, name)):
            bid = r.get("book_id")
            if bid == "general":
                continue
            g = next(iter(groups.get(bid, {"?"})))
            if g != want:
                problems.append(f"{name} 里出现 {bid}（{g}），应为 {want}")
    # CPT 清单的书都属于 A 组
    mpath = os.path.join(args.cpt_dir, "manifest.json")
    if os.path.exists(mpath):
        cm = json.load(open(mpath, encoding="utf-8"))
        for b in cm.get("books", []):
            g = next(iter(groups.get(b["book_id"], {"?"})))
            if g != "A":
                problems.append(f"CPT 清单里的 {b['book_id']} 属于 {g}，不是 A 组")
    return {"ok": not problems, "detail": {"books": len(groups), "problems": problems[:20], "problem_count": len(problems)}}


def gate_g5(args, gate):
    p = os.path.join(args.ledger_dir, "audit_result.json")
    if not os.path.exists(p):
        return {"ok": False, "detail": {"reason": "audit_result.json 不存在：n5 的人工抽查还没做，不允许进入 SFT"}}
    d = json.load(open(p, encoding="utf-8"))
    checked = int(d.get("checked", 0))
    prec = float(d.get("precision", 0.0))
    ok = checked >= 100 and prec >= 0.9
    return {"ok": ok, "detail": {"checked": checked, "precision": prec, "need": {"checked": 100, "precision": 0.9}}}


def gate_g6(args, gate):
    p = os.path.join(args.sft_dir, "cell_counts.json")
    if not os.path.exists(p):
        return {"ok": False, "detail": {"reason": "cell_counts.json 不存在"}}
    cc = json.load(open(p, encoding="utf-8"))
    thin = []
    for split, bytype in cc.items():
        for typ, bydist in bytype.items():
            for dist, n in bydist.items():
                if n < args.trap_per_cell:
                    thin.append({"split": split, "type": typ, "dist": dist, "n": n, "need": args.trap_per_cell})
    ok = (not thin) or args.allow_thin_cells
    return {"ok": ok, "detail": {"trap_per_cell": args.trap_per_cell, "allow_thin_cells": bool(args.allow_thin_cells),
                                 "thin": thin, "thin_count": len(thin),
                                 "note": "统计力不足，报告里必须标注" if thin else "每格题量达标"}}


def gate_g7(args, man, gate):
    mpath = os.path.join(args.cpt_dir, "manifest.json")
    if not os.path.exists(mpath):
        return {"ok": False, "detail": {"reason": f"{mpath} 不存在"}}
    cm = json.load(open(mpath, encoding="utf-8"))
    bad = []
    for fi in cm.get("files", []):
        p = os.path.join(args.cpt_dir, fi["name"])
        if not os.path.exists(p):
            bad.append(f"{fi['name']} 不存在")
            continue
        if E.sha256_file(p) != fi.get("sha256"):
            bad.append(f"{fi['name']} sha256 不符")
    if cm.get("split_manifest_sha256") != man.get("sha256"):
        bad.append(f"split_manifest_sha256 {cm.get('split_manifest_sha256')} ≠ 当前 {man.get('sha256')}（数据换了却没重打 bin）")
    return {"ok": not bad, "detail": {"files": len(cm.get("files", [])), "problems": bad[:20], "problem_count": len(bad)}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sft-dir", default=E.STEP["07_sft_build"])
    ap.add_argument("--cpt-dir", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--ledger-dir", default=E.STEP["05_ledger"])
    ap.add_argument("--chapters", default=os.path.join(E.STEP["04_filtered"], "chapters.parquet"))
    ap.add_argument("--ngram", type=int, default=8)
    ap.add_argument("--overlap-max", type=float, default=0.2)
    ap.add_argument("--trap-per-cell", type=int, default=30)
    ap.add_argument("--allow-thin-cells", action="store_true")
    ap.add_argument("--ctx", type=int, default=E.CTX)
    ap.add_argument("--out", default=E.STEP["08_gate"])
    a = ap.parse_args()
    print("n8 参数：" + json.dumps(vars(a), ensure_ascii=False))
    started = time.time()
    os.makedirs(a.out, exist_ok=True)

    for p in (a.manifest, a.chapters):
        if not os.path.exists(p):
            raise E.Exit2(f"输入不存在：{p}")
    man = json.load(open(a.manifest, encoding="utf-8"))
    chapters = pd.read_parquet(a.chapters)

    gates = []
    for gid, fn in (("G1", lambda g: gate_g1(a, chapters, man, g)), ("G2", lambda g: gate_g2(a, g)),
                    ("G3", lambda g: gate_g3(a, g)), ("G4", lambda g: gate_g4(a, man, g)),
                    ("G5", lambda g: gate_g5(a, g)), ("G6", lambda g: gate_g6(a, g)),
                    ("G7", lambda g: gate_g7(a, man, g))):
        try:
            d = fn(gid)
        except E.Exit2:
            raise
        except Exception as e:  # noqa: BLE001  门禁本身出错也按失败处理，不能放过
            d = {"ok": False, "detail": {"error": f"{type(e).__name__}: {e}"}}
        gates.append({"id": gid, "ok": bool(d["ok"]), **{k: v for k, v in d.items() if k != "ok"}})
        print(f"  {gid} {'通过' if d['ok'] else '失败'}")

    ok = all(g["ok"] for g in gates)
    report = {"ok": ok, "gates": gates, "built_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with open(os.path.join(a.out, "gate_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    warnings = [f"{g['id']} 失败：{json.dumps(g.get('detail'), ensure_ascii=False)[:200]}" for g in gates if not g["ok"]]
    E.write_review(a.out, "n8 数据门禁", {g["id"]: ("通过" if g["ok"] else "失败") for g in gates}, None, warnings)
    E.write_summary(a.out, "n8_gate", ok, started, vars(a),
                    [{"path": a.manifest, "sha256": E.sha256_file(a.manifest)}],
                    [{"path": os.path.join(a.out, "gate_report.json"), "sha256": E.sha256_file(os.path.join(a.out, "gate_report.json"))}],
                    {"gates": len(gates), "failed": sum(1 for g in gates if not g["ok"])}, warnings)
    print(f"n8 完成：{'全部通过' if ok else '有门禁失败'}（{sum(1 for g in gates if g['ok'])}/{len(gates)}）")
    if not ok:
        raise E.Gate("门禁未通过，下游不能继续：" + "、".join(g["id"] for g in gates if not g["ok"]))


if __name__ == "__main__":
    main()
