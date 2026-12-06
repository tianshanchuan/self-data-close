#!/usr/bin/env python3
"""n5 因果状态账本：事件段切分 → 双抽取（P1 先列状态、P2 先列事件）→ 引文校验 → 别名消解 → 一致性合并 → 账本。

用法：
  python n5_ledger.py --chapters 04_filtered/chapters.parquet --manifest 02_holdout/split_manifest.json \
      --extractor-a api:MODEL_A --extractor-b api:MODEL_B [--max-api-calls N] [--books a01,b01]
  测试：--extractor-a mock:<fixtures>/expected --extractor-b mock:<fixtures>/expected

退出码：0 成功；1 解析失败率超过 2%（门禁）；2 输入错误或真实 API 未配置。
"""
import argparse
import concurrent.futures
import json
import os
import time

import pandas as pd

import n_env as E
import n_common as C
from n_llm import LLM, NotConfigured

FIELDS = ("位置", "伤势生死", "持有", "关系")
PARSE_FAIL_LIMIT = 0.02
ARG_WINDOW = 60
EVIDENCE_MAX = 40
DEAD_BLOCKED = ("位置", "持有")


def norm(s):
    return C.normalize_for_match(s or "")


def build_segments(chapters, manifest_roles, n_tok, max_tokens, soft_tokens, min_tokens):
    """返回 segments DataFrame。每本书内 seg_idx 从 0 连续编号；段落切分规则见 C.split_segment_paragraphs。

    char_start / char_end 是段落在**本章正文**里的字符区间（左闭右开），按段落顺序推进游标算，
    同一章内单调不减；跨章不连续（每章从 0 开始）。
    """
    rows = []
    for bid, sub in chapters.groupby("book_id", sort=False):
        seg_no = 0
        for _, ch in sub.sort_values("chapter_idx").iterrows():
            paras = [p for p in ch.text.split("\n\n") if p]
            groups = C.split_segment_paragraphs(paras, n_tok, max_tokens, soft_tokens, min_tokens)
            cursor = 0
            for j, g in enumerate(groups):
                text = "\n\n".join(g)
                start = ch.text.find(text, cursor)
                if start < 0 and g:                      # 理论上不会发生；退回按首段定位
                    start = ch.text.find(g[0], cursor)
                start = max(start, cursor)
                end = start + len(text)
                cursor = end
                rows.append({"book_id": bid, "seg_idx": seg_no, "chapter_idx": int(ch.chapter_idx),
                             "seg_in_chapter": j, "text": text, "n_tokens": n_tok(text),
                             "char_start": start, "char_end": end,
                             "role": manifest_roles[(bid, int(ch.chapter_idx))]})
                seg_no += 1
    return pd.DataFrame(rows)


def make_mock(facts_dir):
    """测试用 mock：读标准答案 facts。P1 直接返回落在本段的事实；P2 把它们包装成 events/states；P3 不合并。"""
    facts = {}
    for fn in os.listdir(facts_dir):
        if fn.endswith("_facts.jsonl"):
            bid = fn[:-len("_facts.jsonl")]
            facts[bid] = [json.loads(l) for l in open(os.path.join(facts_dir, fn), encoding="utf-8")]

    def in_segment(f, values):
        return f["chapter_idx"] == values["chapter_idx"] and f["evidence_quote"] in values["segment_text"]

    def fact_rows(bid, values):
        seen, out = set(), []
        for f in facts.get(bid, []):
            if in_segment(f, values) and (f["entity"], f["field"], f["evidence_quote"]) not in seen:
                seen.add((f["entity"], f["field"], f["evidence_quote"]))
                out.append({"entity": f["entity"], "field": f["field"], "value": f["value"], "item": f["item"],
                            "item_status": f["item_status"], "other_entity": f["other_entity"],
                            "evidence_quote": f["evidence_quote"]})
        return out

    def fn(kind, values):
        if kind == "p3":
            return {"merges": []}
        bid = values["book_id"]
        if kind == "p1":
            return {"entities_new": [], "facts": fact_rows(bid, values), "unresolved": []}
        if kind == "p2":
            rows = fact_rows(bid, values)
            events = [{"what": r["evidence_quote"], "quote": r["evidence_quote"]} for r in rows]
            states = [{"event_index": i, "entity": r["entity"], "field": r["field"], "value": r["value"],
                       "item": r["item"], "item_status": r["item_status"], "other_entity": r["other_entity"]}
                      for i, r in enumerate(rows)]
            return {"events": events, "states": states, "entities_new": [], "unresolved": []}
        raise E.Exit2(f"mock 不支持 {kind}")
    return fn


def extractor(spec):
    if spec.startswith("mock:"):
        return "mock", None, spec[len("mock:"):]
    if spec.startswith("api:"):
        return "api", spec[len("api:"):], None
    raise E.Exit2(f"抽取器格式错误：{spec}（应为 api:MODEL 或 mock:DIR）")


def fact_key(f):
    return (f["entity"], f["field"], f.get("item") or f.get("other_entity") or "", f["value"], f.get("item_status") or "")


def to_facts_p1(obj):
    return [f for f in (obj or {}).get("facts", []) if isinstance(f, dict)]


def to_facts_p2(obj):
    if not obj:
        return []
    events = obj.get("events", [])
    out = []
    for s in obj.get("states", []):
        i = s.get("event_index")
        if not isinstance(i, int) or i < 0 or i >= len(events):
            continue
        out.append({"entity": s.get("entity"), "field": s.get("field"), "value": s.get("value"),
                    "item": s.get("item"), "item_status": s.get("item_status"), "other_entity": s.get("other_entity"),
                    "evidence_quote": events[i].get("quote", "")})
    return out


def validate(facts, seg_norm, stats):
    ok = []
    for f in facts:
        q = f.get("evidence_quote") or ""
        if not q or len(q) > EVIDENCE_MAX or norm(q) not in seg_norm:
            stats["dropped_no_evidence"] += 1
            continue
        if f.get("field") not in FIELDS or not f.get("entity"):
            stats["dropped_bad_field"] += 1
            continue
        ok.append(f)
    return ok


def merge_two(fa, fb, seg_text, stats):
    """双抽取一致性：同 key 且引文起点相距不超过 ARG_WINDOW 才 agree。其余两边各自留下但 uncertain。"""
    out = []
    used_b = set()
    for f in fa:
        pos_a = seg_text.find(f["evidence_quote"])
        match = None
        for j, g in enumerate(fb):
            if j in used_b or fact_key(g) != fact_key(f):
                continue
            pos_b = seg_text.find(g["evidence_quote"])
            if abs(pos_a - pos_b) <= ARG_WINDOW:
                match = j
                break
        if match is not None:
            used_b.add(match)
            out.append({**f, "agree": True, "uncertain": False, "evidence_char_start": pos_a})
        else:
            stats["single_side"] += 1
            out.append({**f, "agree": False, "uncertain": True, "evidence_char_start": pos_a})
    for j, g in enumerate(fb):
        if j not in used_b:
            stats["single_side"] += 1
            pos_b = seg_text.find(g["evidence_quote"])
            out.append({**g, "agree": False, "uncertain": True, "evidence_char_start": pos_b})
    return out


def new_entity(bid, name):
    return {"book_id": bid, "entity_id": name, "canonical_name": name, "aliases": [],
            "type": "person", "unresolved_mentions": []}


def rebuild_cur(accepted):
    """按已接受事实的顺序重放，重建「当前状态」。P3 把某实体标 unresolved 后要重算。"""
    cur, dead = {}, set()
    for f in accepted:
        e = cur.setdefault(f["entity"], {"位置": None, "伤势": None, "持有": {}, "关系": {}})
        if f["field"] == "位置":
            e["位置"] = f["value"]
        elif f["field"] == "伤势生死":
            e["伤势"] = f["value"]
            if f["value"] == "死亡":
                dead.add(f["entity"])
        elif f["field"] == "持有":
            e["持有"][f.get("item")] = f.get("item_status")
        elif f["field"] == "关系":
            e["关系"][f.get("other_entity")] = f["value"]
    return cur, dead


def p3_values(entities, meta, new_names, chapter_text):
    """P3 的变量：已有实体（名字/别名/首次章节/一句原文）+ 本章新名字（名字 + 一句原文）。"""
    ents = []
    for name in sorted(entities):
        if name in new_names:
            continue
        row, m = entities[name], meta.get(name, {})
        ents.append(f"{name}（别名：{'、'.join(row['aliases']) or '无'}；首次出现：第 {m.get('chapter', '?')} 章；"
                    f"原文：{m.get('quote', '')[:40]}）")
    news = [f"{n}（原文：{meta.get(n, {}).get('quote', '')[:40]}）" for n in sorted(new_names)]
    return {"entities": "\n".join(ents) or "（无）", "new_names": "\n".join(news) or "（无）"}


def apply_merges(bid, merges, chapter_text, entities, meta, alias_map, ledger, events, accepted, stats):
    """应用 P3 的合并结果（规格页 n5 第 3 步）。

    - confidence >= 0.8 且 basis_quote 出现在本章原文里：合并生效，旧名字进 aliases，已有行改挂到规范名。
    - 提出了合并但不够可信 / 依据句对不上：该名字标 unresolved（不猜），它的行从账本状态里摘掉。
    """
    unresolved = set()
    for m in merges or []:
        if not isinstance(m, dict):
            continue
        src, dst = (m.get("from") or "").strip(), (m.get("into") or "").strip()
        if not src or not dst or src == dst:
            continue
        quote = m.get("basis_quote") or ""
        try:
            conf = float(m.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf >= 0.8 and quote and norm(quote) in norm(chapter_text):
            canon = alias_map.get(dst, dst)
            alias_map[src] = canon
            src_row = entities.pop(src, None)
            row = entities.setdefault(canon, new_entity(bid, canon))
            row["aliases"] = sorted(set(row["aliases"]) | {src} | set((src_row or {}).get("aliases", [])))
            if src_row:
                row["unresolved_mentions"] += [x for x in src_row["unresolved_mentions"] if x not in row["unresolved_mentions"]]
            meta.setdefault(canon, meta.get(src, {}))
            for r in ledger:
                if r["entity_id"] == src:
                    r["entity_id"] = canon
                if r.get("other_entity_id") == src:
                    r["other_entity_id"] = canon
            for e in events:
                if e["entity_id"] == src:
                    e["entity_id"] = canon
            for f in accepted:
                if f["entity"] == src:
                    f["entity"] = canon
            stats["aliases_merged"] += 1
        else:
            unresolved.add(src)
            entities.setdefault(src, new_entity(bid, src))["unresolved_mentions"].append(
                f"P3 提出合并到「{dst}」但置信度 {conf:.2f} 或依据句不成立")
    for name in unresolved:
        stats["unresolved_entities"] += 1
        accepted[:] = [f for f in accepted if f["entity"] != name]
        for r in ledger:
            if r["entity_id"] == name:
                r["unresolved"] = True
    return unresolved


def process_book(bid, sub, la, lb, lp3, args):
    """处理一本书：段内双抽取 → 校验合并 → 章末 P3 别名消解。同一本书内严格按 seg_idx 串行。"""
    stats = {"dropped_no_evidence": 0, "dropped_bad_field": 0, "single_side": 0, "facts_agree": 0,
             "facts_uncertain": 0, "parse_failed": 0, "dropped_dead_action": 0,
             "aliases_merged": 0, "unresolved_entities": 0, "p3_calls": 0}
    ledger, events, entities, alias_map, meta, accepted = [], [], {}, {}, {}, []
    cur, names, dead = {}, set(), set()
    chapter = None
    new_names = set()
    for _, sg in sub.sort_values("seg_idx").iterrows():
        # 换章：先用 P3 处理上一章新出现的名字
        if chapter is not None and int(sg.chapter_idx) != chapter:
            new_names = finish_chapter(bid, chapter, chapter_text, new_names, lp3, entities, meta,
                                       alias_map, ledger, events, accepted, stats)
            cur, dead = rebuild_cur(accepted)
            chapter_text = ""
        if chapter != int(sg.chapter_idx):
            chapter, new_names = int(sg.chapter_idx), set()
            chapter_text = ""
        chapter_text += sg.text + "\n"
        ents = [{"name": n, "位置": cur.get(n, {}).get("位置"), "伤势": cur.get(n, {}).get("伤势"),
                 "持有": list(cur.get(n, {}).get("持有", {}).items()),
                 "关系": list(cur.get(n, {}).get("关系", {}).items())} for n in sorted(names)]
        prev_table = C.render_state_table(ents) if ents else "（无）"
        vals = {"book_id": bid, "known_entities": "\n".join(sorted(names)) or "（无）",
                "prev_state_table": prev_table, "chapter_idx": int(sg.chapter_idx),
                "seg_idx": int(sg.seg_idx), "segment_text": sg.text}
        pa = la.call_json("p1", la.model, vals)
        # votes=1：只跑 P1（工作台方案第九节的卡片参数）；votes=2：P1+P2 双抽取一致性（接口规格的默认做法）
        pb = lb.call_json("p2", lb.model, vals) if args.votes >= 2 else None
        if pa is None or (args.votes >= 2 and pb is None):
            stats["parse_failed"] += 1
            continue
        seg_norm = norm(sg.text)
        fa = validate(to_facts_p1(pa), seg_norm, stats)
        if pb is None:
            merged = [{**f, "agree": True, "uncertain": False,
                       "evidence_char_start": sg.text.find(f["evidence_quote"])} for f in fa]
        else:
            fb = validate(to_facts_p2(pb), seg_norm, stats)
            merged = merge_two(fa, fb, sg.text, stats)
        # 实体登记（新名字记进本章的 new_names，章末交给 P3 判别名）
        for f in merged:
            name = alias_map.get(f["entity"], f["entity"])
            f["entity"] = name
            if f.get("other_entity"):
                f["other_entity"] = alias_map.get(f["other_entity"], f["other_entity"])
            if name not in entities:
                entities[name] = new_entity(bid, name)
                meta[name] = {"chapter": int(sg.chapter_idx), "quote": f["evidence_quote"]}
                new_names.add(name)
            names.add(name)
        # 逻辑规则：死亡后的位置、持有变化标记 uncertain；修复类引文才能让「损毁」变回「完好」
        for f in merged:
            e = f["entity"]
            if e in dead and f["field"] in DEAD_BLOCKED and f["agree"]:
                f["uncertain"] = True
                f["reason"] = "dead_then_action"
                stats["dropped_dead_action"] += 1
            if f["field"] == "持有" and f.get("item_status") == "完好":
                prev = cur.get(e, {}).get("持有", {}).get(f.get("item"))
                if prev in ("损毁", "丢失") and not any(w in f["evidence_quote"] for w in ("修", "重铸", "修复", "换了")):
                    f["uncertain"] = True
                    f["reason"] = "item_restored_without_repair"
        # 接受：agree 且不 uncertain 的事实更新当前状态
        for f in merged:
            if f["agree"] and not f["uncertain"]:
                stats["facts_agree"] += 1
                e = cur.setdefault(f["entity"], {"位置": None, "伤势": None, "持有": {}, "关系": {}})
                old = None
                if f["field"] == "位置":
                    old, e["位置"] = e["位置"], f["value"]
                elif f["field"] == "伤势生死":
                    old, e["伤势"] = e["伤势"], f["value"]
                    if f["value"] == "死亡":
                        dead.add(f["entity"])
                elif f["field"] == "持有":
                    old = e["持有"].get(f.get("item"))
                    e["持有"][f.get("item")] = f.get("item_status")
                elif f["field"] == "关系":
                    old = e["关系"].get(f.get("other_entity"))
                    e["关系"][f.get("other_entity")] = f["value"]
                accepted.append({"entity": f["entity"], "field": f["field"], "value": f["value"],
                                 "item": f.get("item"), "item_status": f.get("item_status"),
                                 "other_entity": f.get("other_entity")})
                events.append({"book_id": bid, "seg_idx": int(sg.seg_idx), "entity_id": f["entity"],
                               "field": f["field"],
                               "item_or_other": f.get("item") or f.get("other_entity") or "", "old_value": old,
                               "new_value": f.get("item_status") if f["field"] == "持有" else f["value"],
                               "evidence_quote": f["evidence_quote"]})
            else:
                stats["facts_uncertain"] += 1
            ledger.append({"book_id": bid, "seg_idx": int(sg.seg_idx), "entity_id": f["entity"], "field": f["field"],
                           "value": f["value"], "item": f.get("item"), "item_status": f.get("item_status"),
                           "other_entity_id": f.get("other_entity"), "valid_from_seg": int(sg.seg_idx),
                           "evidence_seg": int(sg.seg_idx), "evidence_quote": f["evidence_quote"],
                           "evidence_char_start": int(f["evidence_char_start"]), "agree": bool(f["agree"]),
                           "uncertain": bool(f["uncertain"]), "unresolved": False, "role": sg.role,
                           "reason": f.get("reason")})
        # P1/P2 明确说「不知道指谁」的提及，记到 unresolved_mentions（不影响账本）
        for obj in (pa, pb):
            for u in (obj or {}).get("unresolved", []) or []:
                if isinstance(u, dict) and u.get("mention"):
                    holder = entities.setdefault(u["mention"], new_entity(bid, u["mention"]))
                    holder["unresolved_mentions"].append(f"{u.get('reason') or '未消解'}（第 {int(sg.chapter_idx)} 章）")
    # 最后一章
    if chapter is not None:
        finish_chapter(bid, chapter, chapter_text, new_names, lp3, entities, meta,
                       alias_map, ledger, events, accepted, stats)
    return ledger, events, list(entities.values()), stats


def finish_chapter(bid, chapter, chapter_text, new_names, lp3, entities, meta, alias_map, ledger, events, accepted, stats):
    """章末 P3：对本章新出现的名字做别名消解（规格页 n5 第 3 步）。"""
    if not new_names:
        return set()
    stats["p3_calls"] += 1
    obj = lp3.call_json("p3", lp3.model, p3_values(entities, meta, new_names, chapter_text)) or {}
    apply_merges(bid, obj.get("merges"), chapter_text, entities, meta, alias_map, ledger, events, accepted, stats)
    return set()


def make_llms(a, mock_fn, model_a, model_b):
    """按需新建一组 LLM（每本书一组，避免多线程共用计数器）。缓存目录共享，内容寻址，不会互相覆盖。"""
    cache = os.path.join(a.out, "cache")
    if mock_fn is not None:
        la = LLM(cache, backend="mock", mock_fn=mock_fn)
        lb = LLM(cache, backend="mock", mock_fn=mock_fn)
        lp3 = LLM(cache, backend="mock", mock_fn=mock_fn)
        la.model = lb.model = lp3.model = "mock"
    else:
        la = LLM(cache, backend="api", max_calls=a.max_api_calls)
        lb = LLM(cache, backend="api", max_calls=a.max_api_calls)
        lp3 = LLM(cache, backend="api", max_calls=a.max_api_calls)
        la.model, lb.model, lp3.model = model_a, model_b, model_a
    return la, lb, lp3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chapters")  # 位置参数1：卡片侧第一上游（IN_CHAPTERS）
    ap.add_argument("manifest")  # 位置参数2：卡片侧第二上游（IN_MANIFEST）
    ap.add_argument("--extractor-a", required=True)
    ap.add_argument("--extractor-b", required=True)
    ap.add_argument("--max-api-calls", type=int, default=None)
    ap.add_argument("--seg-max-tokens", type=int, default=800)
    ap.add_argument("--seg-soft-tokens", type=int, default=300)
    ap.add_argument("--seg-min-tokens", type=int, default=100)
    ap.add_argument("--votes", type=int, choices=[1, 2], default=2,
                    help="抽取票数：2=P1+P2 双抽取一致性（默认）；1=只用 P1，不做一致性合并")
    ap.add_argument("--workers", type=int, default=1, help="并发处理的书数（同一本书内严格串行）")
    ap.add_argument("--books", default=None)
    ap.add_argument("--out", default=E.STEP["05_ledger"])
    a = ap.parse_args()
    print("n5 参数：" + json.dumps(vars(a), ensure_ascii=False))
    if a.workers < 1:
        raise E.Exit2(f"--workers 必须 >= 1，收到 {a.workers}")
    started = time.time()
    os.makedirs(a.out, exist_ok=True)
    chapters = pd.read_parquet(a.chapters)
    chapters = chapters[chapters.keep] if "keep" in chapters.columns else chapters
    if a.books:
        chapters = chapters[chapters.book_id.isin(a.books.split(","))]
    man = json.load(open(a.manifest, encoding="utf-8"))
    roles = {(c["book_id"], c["chapter_idx"]): c["role"] for c in man["chapters"]}

    kind_a, model_a, dir_a = extractor(a.extractor_a)
    kind_b, model_b, _ = extractor(a.extractor_b)
    mock_fn = None
    if "mock" in (kind_a, kind_b):
        if kind_a != kind_b:
            raise E.Exit2("测试时两个抽取器都要用 mock")
        mock_fn = make_mock(dir_a)

    segs = build_segments(chapters, roles, E.n_tokens, a.seg_max_tokens, a.seg_soft_tokens, a.seg_min_tokens)
    segs.to_parquet(os.path.join(a.out, "segments.parquet"), index=False)

    groups = [(bid, sub) for bid, sub in segs.groupby("book_id", sort=False)]

    def run_book(item):
        bid, sub = item
        la, lb, lp3 = make_llms(a, mock_fn, model_a, model_b)
        led, evs, ents, st = process_book(bid, sub, la, lb, lp3, a)
        st["api_calls"] = la.calls + lb.calls + lp3.calls
        st["cache_hits"] = la.cache_hits + lb.cache_hits + lp3.cache_hits
        return led, evs, ents, st

    if a.workers == 1 or len(groups) <= 1:
        results = [run_book(g) for g in groups]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
            results = list(ex.map(run_book, groups))

    keys = ("dropped_no_evidence", "dropped_bad_field", "single_side", "facts_agree", "facts_uncertain",
            "parse_failed", "dropped_dead_action", "aliases_merged", "unresolved_entities", "p3_calls",
            "api_calls", "cache_hits")
    stats = {k: sum(r[3][k] for r in results) for k in keys}
    ledger, events, entities = [], [], []
    for bid, (led, evs, ents, _) in zip([g[0] for g in groups], results):
        for i, r in enumerate(led):
            r["_ord"] = i
        for i, e in enumerate(evs):
            e["_ord"] = i
        ledger += led
        events += evs
        entities += ents

    total_calls = max(1, a.votes * len(segs) + stats["p3_calls"])
    fail_rate = stats["parse_failed"] / total_calls
    # 固定顺序，保证 --workers 变化不改变产物
    led = pd.DataFrame(ledger).sort_values(["book_id", "_ord"]).drop(columns=["_ord"]).reset_index(drop=True) \
        if ledger else pd.DataFrame(ledger)
    if len(led):
        led["fact_id"] = [f"{b}-f{i:06d}" for i, b in enumerate(led.book_id)]
        led["valid_to_seg"] = None
        for key, grp in led[led.agree & ~led.uncertain].groupby(["book_id", "entity_id", "field"]):
            idx = grp.sort_values("valid_from_seg").index
            for i, j in zip(idx[:-1], idx[1:]):
                led.loc[i, "valid_to_seg"] = int(led.loc[j, "valid_from_seg"])
        # 列顺序对齐接口规格 n5 的表定义：fact_id 打头，valid_to_seg 紧跟在 valid_from_seg 后面。
        # seg_idx 与 reason 是额外列（seg_idx 与 evidence_seg 同值，reason 记录被标 uncertain 的原因），排在规格列之后。
        spec_cols = ["fact_id", "book_id", "entity_id", "field", "value", "item", "item_status", "other_entity_id",
                     "valid_from_seg", "valid_to_seg", "evidence_seg", "evidence_quote", "evidence_char_start",
                     "agree", "uncertain", "unresolved", "role"]
        led = led[[c for c in spec_cols if c in led.columns] + [c for c in led.columns if c not in spec_cols]]
    led.to_parquet(os.path.join(a.out, "ledger.parquet"), index=False)
    ev = pd.DataFrame(events).sort_values(["book_id", "_ord"]).drop(columns=["_ord"]).reset_index(drop=True) \
        if events else pd.DataFrame(events)
    ev.to_parquet(os.path.join(a.out, "events.parquet"), index=False)
    ent = pd.DataFrame(entities).sort_values(["book_id", "entity_id"]).reset_index(drop=True) \
        if entities else pd.DataFrame(entities)
    ent.to_parquet(os.path.join(a.out, "entities.parquet"), index=False)
    # 审计抽样：100 个事件段（不足则全部），连同段落原文和抽到的事实，供人工核对
    rng = E.rng_for(5)
    pick = segs.sample(n=min(100, len(segs)), random_state=rng.randint(0, 10**6)) if len(segs) else segs
    with open(os.path.join(a.out, "audit_sample.jsonl"), "w", encoding="utf-8") as f:
        for _, sg in pick.iterrows():
            fs = led[(led.book_id == sg.book_id) & (led.seg_idx == sg.seg_idx)].to_dict("records") if len(led) else []
            f.write(json.dumps({"book_id": sg.book_id, "seg_idx": int(sg.seg_idx), "text": sg.text,
                                "facts": fs}, ensure_ascii=False, default=str) + "\n")
    audit_path = os.path.join(a.out, "audit_result.json")
    if not os.path.exists(audit_path):
        with open(audit_path, "w", encoding="utf-8") as f:
            json.dump({"checked": 0, "total_facts": 0, "correct_facts": 0, "precision": 0.0,
                       "note": "待人工填写：抽查 audit_sample.jsonl，填 checked、total_facts、correct_facts，precision=correct/total"},
                      f, ensure_ascii=False, indent=1)
    warnings = []
    if stats["unresolved_entities"]:
        warnings.append(f"{stats['unresolved_entities']} 个实体别名未消解，账本对应行已标 unresolved")
    if fail_rate > PARSE_FAIL_LIMIT:
        E.write_summary(a.out, "n5_ledger", False, started, vars(a), [], [], {**stats, "fail_rate": fail_rate}, ["解析失败率超过 2%，门禁失败"])
        raise E.Gate(f"解析失败率 {fail_rate:.1%} 超过 2%")
    E.write_summary(a.out, "n5_ledger", True, started, vars(a),
                    [{"path": a.chapters, "sha256": E.sha256_file(a.chapters)}],
                    [{"path": os.path.join(a.out, "ledger.parquet"), "sha256": E.sha256_file(os.path.join(a.out, "ledger.parquet"))}],
                    {**stats, "segments": len(segs), "ledger_rows": len(led), "fail_rate": fail_rate,
                     "entities": len(ent)},
                    warnings)
    rs = E.rng_for(5, 1)
    samples = [json.dumps(r, ensure_ascii=False, default=str) for r in
               (led.sample(n=min(5, len(led)), random_state=rs.randint(0, 10**6)).to_dict("records") if len(led) else [])]
    E.write_review(a.out, "n5 因果状态账本", {
        "事件段": len(segs), "账本行": len(led), "事件行": len(ev), "实体": len(ent),
        "双抽取一致(agree)": stats["facts_agree"], "单边/不确定": stats["facts_uncertain"],
        "单边条数": stats["single_side"], "引文不合规丢弃": stats["dropped_no_evidence"],
        "字段不合规丢弃": stats["dropped_bad_field"], "死亡后动作标记": stats["dropped_dead_action"],
        "P3 调用次数": stats["p3_calls"], "别名合并": stats["aliases_merged"],
        "未消解实体": stats["unresolved_entities"], "解析失败率": f"{fail_rate:.2%}",
    }, samples, warnings)
    print(f"n5 完成：段 {len(segs)}，账本 {len(led)} 行，合格 {stats['facts_agree']}，不确定 {stats['facts_uncertain']}，"
          f"别名合并 {stats['aliases_merged']}，P3 调用 {stats['p3_calls']}")


if __name__ == "__main__":
    try:
        main()
    except NotConfigured as e:
        raise E.Exit2(str(e))
