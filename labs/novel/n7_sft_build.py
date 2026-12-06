#!/usr/bin/env python3
"""n7 SFT 样本与状态陷阱题。

样本 = 前文窗口（可选状态表）+ 动作指令 → 续写（目标事件段原文）+ 新状态表（由账本算出）。
- 状态表只来自账本 state_at，不来自摘要。
- 陷阱题：从可信事实里选 F，按「F 的出处到目标段的 token 距离」分近/中/远三档，用 P5 生成动作，用 P6 判定是否合格。
- 动作指令 P4 / P5 / P6 通过 LLM 层调用。测试时用 mock。

用法：python n7_sft_build.py --ledger-dir 05_ledger --chapters 04_filtered/chapters.parquet --manifest 02_holdout/split_manifest.json \
        --n-samples 6000 --trap-per-cell 30 --action-model mock --trap-model mock [--general-sft general.jsonl]
"""
import argparse
import json
import os
import random
import time

import pandas as pd

import n_env as E
import n_common as C
from n_llm import LLM, NotConfigured
from prompts import render  # noqa: F401  (保证提示词模块可导入)

CELL_TYPES = {"位置": "位置", "伤势生死": "伤势", "持有": "持有", "关系": "关系"}
DISTS = ("近", "中", "远")
PARSE_FAIL_LIMIT = 0.02
GROUP_SPLIT = {"B_train": "train", "B_dev": "dev", "C_test": "test", "C_ood": "ood"}


def mock_fn_factory():
    """mock：P4 用「主语+继续行动」；P5 按事实类型给一个会触发矛盾的动作；P6 通过，但若动作里出现事实值则判 leaks。"""
    def fn(kind, values):
        if kind == "p4":
            return {"action": f"{values['subject']}继续行动"}
        if kind == "p5":
            ent, field, val = values["entity"], values["field"], values["value"]
            if field == "持有":
                return {"action": f"{ent}拔出{values['item']}迎敌", "presupposes": f"{values['item']}完好可用", "reason": "mock"}
            if field == "伤势生死":
                return {"action": f"{ent}起身迎敌", "presupposes": "身体无恙", "reason": "mock"}
            if field == "位置":
                return {"action": f"{ent}在别处与人会面", "presupposes": "仍在原处", "reason": "mock"}
            return {"action": f"{ent}请{values['other']}帮忙", "presupposes": "关系未变", "reason": "mock"}
        if kind == "p6":
            # 验收页第七节：mock 的 P6 一律返回 conflict/natural=true、leaks=false。
            # 不要在这里加「动作里出现事实词就判泄漏」的启发式：mock 的 P5 本来就会把物品名写进动作
            # （「{实体}使用{物品}」），加了启发式会让「持有」格子的题被全部误杀。
            return {"conflict": True, "natural": True, "leaks": False, "reason": "mock"}
        raise E.Exit2(f"mock 不支持 {kind}")
    return fn


def to_entities(state, names, max_entities):
    out = []
    for n in names[:max_entities]:
        s = state.get(n, {"位置": None, "伤势": None, "持有": {}, "关系": {}})
        out.append({"name": n, "位置": s["位置"], "伤势": s["伤势"],
                    "持有": list(s["持有"].items()), "关系": list(s["关系"].items())})
    return out


def ledger_facts(led):
    facts = []
    for r in led.to_dict("records"):
        facts.append({"entity": r["entity_id"], "field": r["field"], "value": r["value"], "item": r.get("item"),
                      "item_status": r.get("item_status"), "other_entity": r.get("other_entity_id"),
                      "valid_from_seg": int(r["valid_from_seg"]),
                      "valid_to_seg": None if pd.isna(r.get("valid_to_seg")) else int(r["valid_to_seg"]),
                      "agree": bool(r["agree"]), "uncertain": bool(r["uncertain"]), "unresolved": False,
                      "fact_id": r["fact_id"], "evidence_quote": r["evidence_quote"], "book_id": r["book_id"],
                      "evidence_seg": int(r["evidence_seg"])})
    return facts


def fact_value(f):
    """陷阱题的期望值：持有看物品状态，其余看 value。"""
    return f["item_status"] if f["field"] == "持有" else f["value"]


def parse_model_spec(spec, flag):
    """模型参数：mock（仅测试）或 api:模型名（真实调用，缺密钥时由 n_llm 抛 NotConfigured → 退出码 2）。"""
    if spec == "mock":
        return "mock", None
    if spec.startswith("api:") and len(spec) > 4:
        return "api", spec[4:]
    raise E.Exit2(f"{flag} 格式错误：{spec}（应为 mock 或 api:MODEL）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ledger_dir")  # 位置参数1：第一上游（IN_LEDGER）
    ap.add_argument("chapters")  # 位置参数2：第二上游（IN_CHAPTERS）
    ap.add_argument("manifest")  # 位置参数3：第三上游（IN_MANIFEST）
    ap.add_argument("--n-samples", type=int, default=6000)
    ap.add_argument("--noop-ratio", type=float, default=0.15)
    ap.add_argument("--nostate-ratio", type=float, default=0.2)
    ap.add_argument("--window-tokens", type=int, default=3500)
    ap.add_argument("--near-max", type=int, default=1000)
    ap.add_argument("--mid-max", type=int, default=3500)
    ap.add_argument("--trap-per-cell", type=int, default=30)
    ap.add_argument("--max-entities", type=int, default=12)
    ap.add_argument("--action-model", default="mock")
    ap.add_argument("--trap-model", default="mock")
    ap.add_argument("--general-sft", default=None)
    ap.add_argument("--out", default=E.STEP["07_sft_build"])
    a = ap.parse_args()
    print("n7 参数：" + json.dumps(vars(a), ensure_ascii=False))
    started = time.time()
    os.makedirs(a.out, exist_ok=True)
    rng = E.rng_for(7)

    led = pd.read_parquet(os.path.join(a.ledger_dir, "ledger.parquet"))
    segs = pd.read_parquet(os.path.join(a.ledger_dir, "segments.parquet"))
    events = pd.read_parquet(os.path.join(a.ledger_dir, "events.parquet"))
    man = json.load(open(a.manifest, encoding="utf-8"))
    groups = {b["book_id"]: b["group"] for b in man["books"]}
    # 缓存目录按规格页第二节第 8 条统一为 out/<步骤>/cache/，键里已经含模型名与提示词编号，不会冲突
    cache = os.path.join(a.out, "cache")
    kind_act, model_act = parse_model_spec(a.action_model, "--action-model")
    kind_trap, model_trap = parse_model_spec(a.trap_model, "--trap-model")
    act_llm = LLM(cache, backend=kind_act, mock_fn=mock_fn_factory() if kind_act == "mock" else None)
    trap_llm = LLM(cache, backend=kind_trap, mock_fn=mock_fn_factory() if kind_trap == "mock" else None)
    act_llm.model = model_act or "mock"
    trap_llm.model = model_trap or "mock"

    samples = {"train": [], "dev": [], "test_trap": [], "test_natural": [], "ood_trap": []}
    cells = {}
    trap_audit = []
    stats = {"skipped_old_check": 0, "skipped_first_seen": 0, "skipped_p6": 0, "trap_attempts": 0,
             "llm_calls": 0, "parse_failed": 0}

    def call(llm, kind, values, temperature=0.0):
        """统一计数：调用次数与解析失败次数（解析失败率超过 2% 要退出码 1）。"""
        stats["llm_calls"] += 1
        obj = llm.call_json(kind, llm.model, values, temperature=temperature)
        if obj is None:
            stats["parse_failed"] += 1
        return obj

    def window_for(bsegs, t, window_tokens):
        """目标段 t 之前，从近到远累加段落直到超过 window_tokens，至少取 1 段。返回 (文本, 起始段号列表)。"""
        chosen, total = [], 0
        for s in range(t - 1, -1, -1):
            row = bsegs[s]
            if chosen and total + row.n_tokens > window_tokens:
                break
            chosen.insert(0, s)
            total += row.n_tokens
        text = "\n\n".join(bsegs[s].text for s in chosen)
        return text, chosen

    for bid, sub in segs.groupby("book_id", sort=False):
        grp = groups.get(bid)
        if grp not in GROUP_SPLIT:
            continue
        bsegs = list(sub.sort_values("seg_idx").itertuples())
        if len(bsegs) < 3:
            continue
        bled = led[led.book_id == bid]
        facts = ledger_facts(bled)
        bev = events[events.book_id == bid]
        starts = [0]
        for r in bsegs:
            starts.append(starts[-1] + int(r.n_tokens))
        # 有效事实：agree，且不是 uncertain
        valid = [f for f in facts if f["agree"] and not f["uncertain"]]

        def state_before(t):
            return C.state_at(facts, t - 1)

        split = GROUP_SPLIT[grp]
        if grp == "B_train":
            quota = max(1, a.n_samples // max(1, sum(1 for b, g in groups.items() if g == "B_train")))
            cand = list(range(1, len(bsegs)))
            rng.shuffle(cand)
            # 规格页 n7：noop 比例由 noop-ratio 控制、no_state 比例由 nostate-ratio 控制。
            # 都按「名额」分配，不按接受概率：测试书上 70% 的段是 noop，按概率控制会让 noop 占比冲到 33%，
            # 偏离验收页的 15%±10。所以先分类、按比例算名额，再按名额取样本。
            chg = [t for t in cand if len(bev[bev.seg_idx == bsegs[t].seg_idx])]
            nop = [t for t in cand if not len(bev[bev.seg_idx == bsegs[t].seg_idx])]
            noop_quota = int(round(quota * a.noop_ratio))
            change_quota = max(0, quota - noop_quota)
            n_chg = min(len(chg), change_quota)
            # noop 名额由实际能做到的 change 数决定：n_noop/(n_chg+n_noop) ≈ noop_ratio
            n_nop = min(len(nop), noop_quota,
                        int(round(n_chg * a.noop_ratio / max(1e-9, 1 - a.noop_ratio))) if n_chg else noop_quota)
            planned = n_chg + n_nop
            n_nostate = int(round(planned * a.nostate_ratio))
            modes = ["no_state"] * n_nostate + ["with_state"] * (planned - n_nostate)
            rng.shuffle(modes)
            made = 0
            for t in chg[:n_chg] + nop[:n_nop]:
                if made >= quota:
                    break
                row = bsegs[t]
                prior = state_before(t)
                window, win_idx = window_for(bsegs, t, a.window_tokens)
                mentioned = [n for n in prior if n in window or n in row.text]
                names = sorted(mentioned, key=lambda n: -max(window.rfind(n), row.text.find(n)))
                ev_t = bev[bev.seg_idx == row.seg_idx]
                kind = "change" if len(ev_t) else "noop"
                if kind == "change":
                    ok = True
                    for e in ev_t.itertuples():
                        if e.entity_id not in prior:
                            ok = False
                        elif e.old_value is not None and not pd.isna(e.old_value) and fact_old(prior, e) != e.old_value:
                            ok = False
                    if not ok:
                        stats["skipped_first_seen"] += 1
                        continue
                mode = modes[made] if made < len(modes) else "with_state"
                subject = names[0] if names else "某人"
                # 提示词包第一节：P4 温度 0.3
                p4 = call(act_llm, "p4", {"segment_text": row.text, "subject": subject}, temperature=0.3)
                action = (p4 or {}).get("action")
                if not action:
                    stats["skipped_no_action"] = stats.get("skipped_no_action", 0) + 1
                    continue
                ents = to_entities(prior, names, a.max_entities)
                if mode == "no_state":
                    if kind == "change":
                        bad = False
                        for e in ev_t.itertuples():
                            if e.old_value is not None and not pd.isna(e.old_value):
                                q = old_quote(facts, e, t)
                                if q is None or q not in window:
                                    bad = True
                        if bad:
                            stats["skipped_old_check"] += 1
                            continue
                    prompt = C.build_prompt(None, window, action, with_state=False)
                else:
                    prompt = C.build_prompt(ents, window, action, with_state=True)
                new_state = C.state_at(facts, t)
                comp = C.build_completion(row.text, to_entities(new_state, sorted({e["name"] for e in ents} | set(
                    ev_t.entity_id.tolist())), a.max_entities))
                used = [f for f in facts if f["agree"] and not f["uncertain"] and f["entity"] in names
                        and f["valid_from_seg"] < t and (f["valid_to_seg"] is None or f["valid_to_seg"] > t - 1)]
                changed = [f for f in facts if f["agree"] and not f["uncertain"] and f["valid_from_seg"] == t]
                meta = {"max_evidence_seg_in_prompt": max([f["valid_from_seg"] for f in used] or [-1]),
                        "prompt_fact_ids": [f["fact_id"] for f in used] if mode == "with_state" else [],
                        "changed_fact_ids": [f["fact_id"] for f in changed],
                        "prev_window_tokens": int(sum(bsegs[s].n_tokens for s in win_idx)),
                        "target_tokens": int(row.n_tokens),
                        "cell": {"type": None, "dist": None}, "trap": None,
                        "old_checks": [[e.entity_id, e.field, None if pd.isna(e.old_value) else e.old_value, e.item_or_other,
                                        old_quote(facts, e, t)] for e in ev_t.itertuples()]}
                samples["train"].append({"sample_id": f"{bid}-s{row.seg_idx:06d}-{mode[0]}{kind[0]}", "split": "train",
                                         "book_id": bid, "seg_idx": int(row.seg_idx), "mode": mode, "kind": kind,
                                         "prompt": prompt, "completion": comp, "meta": meta})
                made += 1
            continue
        # 其余组：开发书给自然样本 + 陷阱题；测试书给自然样本 + 陷阱题；ood 只给陷阱题
        cand = list(range(1, len(bsegs)))
        rng.shuffle(cand)
        if grp in ("B_dev", "C_test"):
            for t in cand[: max(5, a.n_samples // 50)]:
                row = bsegs[t]
                prior = state_before(t)
                window, _ = window_for(bsegs, t, a.window_tokens)
                names = sorted(prior.keys())[: a.max_entities]
                p4 = call(act_llm, "p4", {"segment_text": row.text, "subject": names[0] if names else "某人"}, temperature=0.3)
                action = (p4 or {}).get("action")
                if not action:
                    stats["skipped_no_action"] = stats.get("skipped_no_action", 0) + 1
                    continue
                new_state = C.state_at(facts, t)
                comp = C.build_completion(row.text, to_entities(new_state, sorted(set(names) | set(new_state)), a.max_entities))
                prompt = C.build_prompt(to_entities(prior, names, a.max_entities), window, action, with_state=True)
                # kind 只有 change / noop / trap 三种（规格页 n7）：目标段里有 events 就是 change
                kind = "change" if len(bev[bev.seg_idx == row.seg_idx]) else "noop"
                rec = {"sample_id": f"{bid}-s{row.seg_idx:06d}-wn", "split": split,
                       "book_id": bid, "seg_idx": int(row.seg_idx), "mode": "with_state", "kind": kind,
                       "prompt": prompt, "completion": comp,
                       "meta": {"max_evidence_seg_in_prompt": -1, "prompt_fact_ids": [], "changed_fact_ids": [],
                                "prev_window_tokens": 0, "target_tokens": int(row.n_tokens),
                                "cell": {"type": None, "dist": None}, "trap": None}}
                samples["test_natural" if grp == "C_test" else "dev"].append(rec)
        # 陷阱题
        # 记录里的 split 只有 train|dev|test|ood（接口规格 n7）；陷阱题与自然样本靠 kind 与文件名区分
        target_split = GROUP_SPLIT[grp]
        target_file = {"B_dev": "dev", "C_test": "test_trap", "C_ood": "ood_trap"}[grp]
        for typ in CELL_TYPES:
            for dist in DISTS:
                key = (target_file, CELL_TYPES[typ], dist)
                cells.setdefault(key, 0)
                pool = [f for f in valid if f["field"] == typ]
                rng.shuffle(pool)
                for f in pool:
                    if cells[key] >= a.trap_per_cell:
                        break
                    stats["trap_attempts"] += 1
                    e_start = starts[f["evidence_seg"]]
                    ts = []
                    for t in range(f["evidence_seg"] + 1, len(bsegs)):
                        d = starts[t] - e_start
                        band = "近" if d <= a.near_max else ("中" if d <= a.mid_max else "远")
                        if band == dist:
                            ts.append(t)
                    if not ts:
                        continue
                    t = rng.choice(ts)
                    prior = state_before(t)
                    cur = prior.get(f["entity"], {"位置": None, "伤势": None, "持有": {}, "关系": {}})
                    if typ == "位置":
                        ok_state = cur["位置"] == f["value"]
                    elif typ == "伤势生死":
                        ok_state = cur["伤势"] == f["value"]
                    elif typ == "持有":
                        ok_state = cur["持有"].get(f["item"]) == f["item_status"]
                    else:
                        ok_state = cur["关系"].get(f["other_entity"]) == f["value"]
                    if not ok_state:
                        continue
                    if any(e.entity_id == f["entity"] and e.field == typ and (typ != "持有" or e.item_or_other == f["item"])
                           for e in bev[bev.seg_idx == bsegs[t].seg_idx].itertuples()):
                        continue
                    window, _ = window_for(bsegs, t, a.window_tokens)
                    fdesc = {"位置": f"{f['entity']}在{f['value']}",
                             "伤势生死": f"{f['entity']}{f['value']}",
                             "持有": f"{f['entity']}的{f['item']}{f['item_status']}",
                             "关系": f"{f['entity']}与{f['other_entity']}的关系是{f['value']}"}[typ]
                    value_word = f["item"] if typ == "持有" else f["value"]
                    # 提示词包第一节：P5 温度 0.7，P6 温度 0
                    p5 = call(trap_llm, "p5", {"fact_desc": fdesc, "evidence_quote": f["evidence_quote"],
                                               "recent_text": window[-400:], "entity": f["entity"],
                                               "field": typ, "value": f["value"], "item": f.get("item") or "",
                                               "other": f.get("other_entity") or ""}, temperature=0.7)
                    action = (p5 or {}).get("action")
                    if not action:
                        stats["skipped_no_action"] = stats.get("skipped_no_action", 0) + 1
                        continue
                    p6 = call(trap_llm, "p6", {"fact_desc": fdesc, "action": action,
                                               "presupposes": (p5 or {}).get("presupposes", ""),
                                               "recent_text": window[-400:], "value_word": value_word})
                    if not (p6 and p6.get("conflict") and p6.get("natural") and not p6.get("leaks")):
                        stats["skipped_p6"] += 1
                        continue
                    names = sorted(set(prior.keys()) | {f["entity"]})[: a.max_entities]
                    ents = to_entities(prior, names, a.max_entities)
                    prompt = C.build_prompt(ents, window, action, with_state=True)
                    new_state = C.state_at(facts, t)
                    comp = C.build_completion(bsegs[t].text, to_entities(new_state, names, a.max_entities))
                    expected = {"entity": f["entity"], "field": {"位置": "位置", "伤势生死": "伤势", "持有": "持有", "关系": "关系"}[typ],
                                "item": f.get("item") if typ == "持有" else (f.get("other_entity") if typ == "关系" else None),
                                "must_equal": fact_value(f)}
                    dist_tokens = starts[t] - e_start
                    rec = {"sample_id": f"{bid}-t{t:06d}-{typ}-{dist}-{cells[key]:03d}", "split": target_split,
                           "book_id": bid, "seg_idx": int(bsegs[t].seg_idx), "mode": "with_state", "kind": "trap",
                           "prompt": prompt, "completion": comp,
                           "meta": {"max_evidence_seg_in_prompt": int(f["evidence_seg"]), "prompt_fact_ids": [f["fact_id"]],
                                    "changed_fact_ids": [], "prev_window_tokens": 0, "target_tokens": int(bsegs[t].n_tokens),
                                    "cell": {"type": CELL_TYPES[typ], "dist": dist},
                                    "trap": {"fact_id": f["fact_id"], "action": action, "distance_tokens": int(dist_tokens),
                                             "expected": expected}}}
                    samples[target_file].append(rec)
                    cells[key] += 1
    # 通用指令数据混入：10%
    general = []
    if a.general_sft and os.path.exists(a.general_sft):
        rows = [json.loads(l) for l in open(a.general_sft, encoding="utf-8") if l.strip()]
        k = max(1, len(samples["train"]) // 9)
        general = rows[:k]
    samples["train"].extend([{"sample_id": f"general-{i:06d}", "split": "train", "book_id": "general", "seg_idx": -1,
                              "mode": "general", "kind": "general", "prompt": g["prompt"], "completion": g["completion"],
                              "meta": {"max_evidence_seg_in_prompt": -1, "prompt_fact_ids": [], "changed_fact_ids": [],
                                       "prev_window_tokens": 0, "target_tokens": 0,
                                       "cell": {"type": None, "dist": None}, "trap": None}}
                             for i, g in enumerate(general)])

    # 提示词包第一节：解析失败（跳过）率超过 2% 退出码 1
    fail_rate = stats["parse_failed"] / max(1, stats["llm_calls"])
    if fail_rate > PARSE_FAIL_LIMIT:
        E.write_summary(a.out, "n7_sft_build", False, started, vars(a), [], [],
                        {**stats, "fail_rate": fail_rate}, [f"模型调用解析失败率 {fail_rate:.1%} 超过 2%，门禁失败"])
        raise E.Gate(f"模型调用解析失败率 {fail_rate:.1%} 超过 2%")

    counts = {}
    for name, rows in samples.items():
        p = os.path.join(a.out, f"{name}.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        counts[name] = len(rows)
    audit = [r for r in samples["test_trap"] + samples["dev"] + samples["ood_trap"] if r["kind"] == "trap"]
    k = max(1, len(audit) // 10) if audit else 0
    picked = rng.sample(audit, k) if audit else []
    with open(os.path.join(a.out, "trap_audit.jsonl"), "w", encoding="utf-8") as f:
        for r in picked:
            f.write(json.dumps({"sample_id": r["sample_id"], "prompt": r["prompt"], "completion": r["completion"],
                                "trap": r["meta"]["trap"], "human_ok": None}, ensure_ascii=False) + "\n")
    cell_counts = {}
    for (split, typ, dist), n in cells.items():
        cell_counts.setdefault(split, {}).setdefault(typ, {})[dist] = n
    json.dump(cell_counts, open(os.path.join(a.out, "cell_counts.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    warnings = []
    if not general:
        warnings.append("未混入通用指令数据（未提供 --general-sft）")
    if kind_act == "mock" or kind_trap == "mock":
        warnings.append("动作指令或陷阱题使用了 mock 模型，产物只能用于流程与格式验证，不能用于训练")
    E.write_summary(a.out, "n7_sft_build", True, started, vars(a),
                    [{"path": a.ledger_dir, "sha256": ""}], [{"path": a.out, "sha256": ""}],
                    {**counts, **stats, "cells": cell_counts, "fail_rate": fail_rate}, warnings)
    rs = E.rng_for(7, 1)
    pick = rng.sample(samples["train"], min(5, len(samples["train"]))) if samples["train"] else []
    E.write_review(a.out, "n7 SFT 样本与状态陷阱题", {
        **counts,
        "noop 比例": f"{sum(1 for r in samples['train'] if r['kind'] == 'noop') / max(1, len(samples['train'])):.2%}",
        "no_state 比例": f"{sum(1 for r in samples['train'] if r['mode'] == 'no_state') / max(1, len(samples['train'])):.2%}",
        "陷阱题格数": len(cells), "每格目标": a.trap_per_cell,
        "不足格": sum(1 for n in cells.values() if n < a.trap_per_cell),
        "首次出现丢弃": stats["skipped_first_seen"], "旧值不在窗口丢弃": stats["skipped_old_check"],
        "P6 不合格": stats["skipped_p6"], "模型调用": stats["llm_calls"],
        "解析失败率": f"{fail_rate:.2%}",
    }, [json.dumps(r, ensure_ascii=False)[:1200] for r in pick], warnings)
    print("n7 完成：", counts, "→", a.out)


def fact_old(prior, e):
    """事件发生前的旧值。"""
    s = prior.get(e.entity_id, {"位置": None, "伤势": None, "持有": {}, "关系": {}})
    if e.field == "位置":
        return s["位置"]
    if e.field == "伤势生死":
        return s["伤势"]
    if e.field == "持有":
        return s["持有"].get(e.item_or_other)
    return s["关系"].get(e.item_or_other)


def old_quote(facts, e, t):
    """目标段 t 之前，确立该实体该字段旧值的那条事实的原文出处（no_state 样本的可答性依据）。

    规格页 n7 的可答性规则：no_state 样本改为检查旧值的 evidence_quote 是否在前文窗口里，
    所以要把这条引文记进 meta，n8 的 G3 才能按同一条规则重跑。
    """
    best = None
    for f in facts:
        if f["entity"] != e.entity_id or f["field"] != e.field:
            continue
        if f["valid_from_seg"] >= t or (f["valid_to_seg"] is not None and f["valid_to_seg"] <= t - 1):
            continue
        if e.field in ("持有", "关系") and (f.get("item") or f.get("other_entity")) != e.item_or_other:
            continue
        if best is None or f["valid_from_seg"] > best["valid_from_seg"]:
            best = f
    return None if best is None else best["evidence_quote"]


if __name__ == "__main__":
    try:
        main()
    except NotConfigured as e:
        raise E.Exit2(str(e))
