#!/usr/bin/env python3
"""n3 去重：书级、章节级、训练池对留出集。被判重复的章节保留在表里，只标 dup_flag，下游只取 dup_flag == none。

用法：python n3_dedup.py --chapters 01_raw/chapters.parquet --manifest 02_holdout/split_manifest.json \
        [--ngram 5 --num-perm 128 --sim 0.8 --book-sim 0.5]
"""
import argparse
import csv
import json
import os
import time
from itertools import combinations

import pandas as pd
from datasketch import MinHash, MinHashLSH

import n_env as E
import n_common as C

ROLE_PRIORITY = {"test": 0, "ood": 1, "dev": 2, "train": 3, "val_block": 4, "buffer": 4}
GROUP_PRIORITY = {"C_test": 0, "C_ood": 1, "B_dev": 2, "B_train": 3, "A": 4}
HOLDOUT_ROLES = {"val_block", "dev", "test", "ood"}
BOOK_HEAD_CHAPTERS = 20
REVIEW_RATE = 0.05


def jaccard(a, b):
    return len(a & b) / max(1, len(a | b))


def _compress(nums):
    """章节序号压成区间（实现见 n_common.compress_ranges）。"""
    return C.compress_ranges(nums)


def position_groups(df, ngram):
    """把被标记的章节按（书, kind, 指向类型）分组，返回 [(book, kind, 指向类型, 章节号列表)]。

    指向类型区分：整书重复 / 本书内重复 / 指向空或超短章（归一化后不足 ngram 字，字符 n-gram 只剩一个幽灵空 gram）/
    跨书重复。空壳章之所以全被判重，就是因为 char_ngrams('') 返回 {''}，空集之间 Jaccard = 1。
    """
    degenerate = {f"{r.book_id}:{r.chapter_idx}": len(C.normalize_for_match(r.text)) < ngram
                  for _, r in df.iterrows()}
    groups = {}
    for _, r in df[df.dup_flag != "none"].iterrows():
        tgt = "" if r.dup_of is None else str(r.dup_of)
        if r.dup_flag == "book_dup":
            cls = f"整书重复→{tgt}"
        elif ":" not in tgt:
            cls = "重复（目标未知）"
        elif degenerate.get(tgt):
            cls = f"指向空/超短章（{tgt}）"
        elif tgt.split(":")[0] == r.book_id:
            cls = "本书内重复"
        else:
            cls = f"跨书重复（{tgt}）"
        groups.setdefault((r.book_id, r.dup_flag, cls), []).append(int(r.chapter_idx))
    return [(b, k, c, sorted(v)) for (b, k, c), v in sorted(groups.items(), key=lambda kv: (kv[0][0], -len(kv[1]), kv[0][2]))]


def positions_md(df, ngram):
    """review.md 里的「删除位置」段落：每条给出可直接核对的章节序号区间。"""
    groups = position_groups(df, ngram)
    if not groups:
        return ["## 删除位置", "", "无。"], []
    lines = ["## 删除位置", "", "| 书 | 条数 | 类型 | 章节序号（chapter_idx，1 起） |", "| --- | --- | --- | --- |"]
    for b, k, c, v in groups:
        lines.append(f"| {b} | {len(v)} | {k}·{c} | {_compress(v)} |")
    csv_rows = [{"book_id": r.book_id, "chapter_idx": int(r.chapter_idx), "dup_flag": r.dup_flag,
                 "dup_of": "" if r.dup_of is None else str(r.dup_of), "n_chars": int(r.n_chars)}
                for _, r in df[df.dup_flag != "none"].sort_values(["book_id", "chapter_idx"]).iterrows()]
    return lines, csv_rows


def minhash(grams, num_perm, seed=1):
    m = MinHash(num_perm=num_perm, seed=seed)
    for g in grams:
        m.update(g.encode("utf-8"))
    return m


def book_dedup(df, books, ngram, book_sim):
    """书级：前 20 章拼起来算字符 n-gram Jaccard。保留优先级：角色 > 组 > 章节数多 > book_id 小。"""
    grams = {}
    for bid, sub in df.groupby("book_id"):
        txt = "".join(sub.sort_values("chapter_idx").head(BOOK_HEAD_CHAPTERS).text.tolist())
        grams[bid] = C.char_ngrams(txt, ngram)
    group = {b["book_id"]: b["group"] for b in books}
    nch = df.groupby("book_id").size().to_dict()
    loser_of = {}
    for a, b in combinations(sorted(grams), 2):
        if jaccard(grams[a], grams[b]) < book_sim:
            continue
        def rank(x):
            return (GROUP_PRIORITY[group[x]], -nch[x], x)
        win, lose = sorted([a, b], key=rank)
        loser_of[lose] = win
    return loser_of


def chapter_dedup(df, sim, ngram, num_perm):
    """章节级（只在训练章节内部）+ 训练池对留出集。返回 {(book, idx): (flag, dup_of)}。"""
    flags = {}
    keyed = df[df.dup_flag == "none"].sort_values(["book_id", "chapter_idx"])
    role_of = keyed.set_index(["book_id", "chapter_idx"]).role.to_dict()
    gram = {}
    mh = {}
    for _, r in keyed.iterrows():
        k = (r.book_id, int(r.chapter_idx))
        gram[k] = C.char_ngrams(r.text, ngram)
        mh[k] = minhash(gram[k], num_perm)
    # 1) 训练池内部：先出现的（书号、章号靠前）保留
    lsh = MinHashLSH(threshold=sim, num_perm=num_perm)
    kept_train = []
    train_keys = [k for k in gram if role_of[k] == "train"]
    for k in train_keys:
        hits = [h for h in lsh.query(mh[k]) if h in gram]
        dup_of = None
        for h in hits:
            if jaccard(gram[k], gram[h]) >= sim:
                dup_of = h
                break
        if dup_of is None:
            lsh.insert(k, mh[k])
            kept_train.append(k)
        else:
            flags[k] = ("chapter_dup", dup_of)
    # 2) 训练池对留出集：留出章节的索引，训练章节命中即标 leak
    hold = [k for k in gram if role_of[k] in HOLDOUT_ROLES]
    hidx = MinHashLSH(threshold=sim, num_perm=num_perm)
    for k in hold:
        hidx.insert(k, mh[k])
    for k in kept_train:
        for h in hidx.query(mh[k]):
            if jaccard(gram[k], gram[h]) >= sim:
                flags[k] = ("leak_to_holdout", h)
                break
    return flags


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chapters")  # 位置参数1：卡片侧第一上游（IN_CHAPTERS）
    ap.add_argument("manifest")  # 位置参数2：卡片侧第二上游（IN_MANIFEST）
    ap.add_argument("--books-csv", required=True)
    ap.add_argument("--ngram", type=int, default=5)
    ap.add_argument("--num-perm", type=int, default=128)
    ap.add_argument("--sim", type=float, default=0.8)
    ap.add_argument("--book-sim", type=float, default=0.5)
    ap.add_argument("--strict-lineage", action="store_true", help="要求 n1/n2 summary 与输入产物指纹一致")
    ap.add_argument("--out", default=E.STEP["03_dedup"])
    a = ap.parse_args()
    started = time.time()
    E.require_file(a.chapters, "章节输入 ")
    E.require_file(a.manifest, "留出 manifest ")
    E.require_file(a.books_csv, "books.csv ")
    E.verify_upstream_summary(a.chapters, "n1_ingest", a.strict_lineage)
    E.verify_upstream_summary(a.manifest, "n2_holdout", a.strict_lineage)
    os.makedirs(a.out, exist_ok=True)
    print("n3 参数：" + json.dumps(vars(a), ensure_ascii=False))
    df = pd.read_parquet(a.chapters)
    E.require_columns(df, ["book_id", "chapter_idx", "text"], "n1 chapters.parquet ")
    man = json.load(open(a.manifest, encoding="utf-8"))
    roles = {(c["book_id"], int(c["chapter_idx"])): c["role"] for c in man.get("chapters", [])}
    keys = set(zip(df.book_id.astype(str), df.chapter_idx.astype(int)))
    if keys != set(roles):
        missing = sorted(keys - set(roles))[:5]
        extra = sorted(set(roles) - keys)[:5]
        raise E.Exit2(f"n2 manifest 与章节输入不一致：缺角色 {missing}，多角色 {extra}")
    df["role"] = [roles[(str(b), int(i))] for b, i in zip(df.book_id, df.chapter_idx)]
    books = list(csv.DictReader(open(a.books_csv, encoding="utf-8-sig")))
    df["dup_flag"] = "none"
    df["dup_of"] = None

    loser_of = book_dedup(df, books, a.ngram, a.book_sim)
    for lose, win in loser_of.items():
        m = df.book_id == lose
        df.loc[m, "dup_flag"] = "book_dup"
        df.loc[m, "dup_of"] = win

    flags = chapter_dedup(df, a.sim, a.ngram, a.num_perm)
    for (b, i), (flag, of) in flags.items():
        m = (df.book_id == b) & (df.chapter_idx == i)
        df.loc[m, "dup_flag"] = flag
        df.loc[m, "dup_of"] = f"{of[0]}:{of[1]}"

    rate = {b: float((sub.dup_flag != "none").mean()) for b, sub in df.groupby("book_id")}
    needs = sorted(b for b, r in rate.items() if r > REVIEW_RATE)
    by_kind = df[df.dup_flag != "none"].dup_flag.value_counts().to_dict()
    report = {"removed_by_kind": by_kind, "removal_rate_by_book": rate, "needs_review": needs,
              "thresholds": {"ngram": a.ngram, "sim": a.sim, "book_sim": a.book_sim, "num_perm": a.num_perm}}
    df.to_parquet(os.path.join(a.out, "chapters.parquet"), index=False)
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1, default=float)
    warnings = [f"{b} 删除比例 {rate[b]:.1%}，需要人工查看" for b in needs]
    E.write_summary(a.out, "n3_dedup", True, started, vars(a),
                    [{"path": a.chapters, "sha256": E.sha256_file(a.chapters)},
                     {"path": a.manifest, "sha256": E.sha256_file(a.manifest)},
                     {"path": a.books_csv, "sha256": E.sha256_file(a.books_csv)}],
                    [{"path": os.path.join(a.out, "chapters.parquet"), "sha256": E.sha256_file(os.path.join(a.out, "chapters.parquet"))}],
                    {"chapters": len(df), "flagged": int((df.dup_flag != "none").sum()), "by_kind": by_kind}, warnings)
    write_review_md(df, a.out, a.ngram, report["thresholds"], rate, by_kind, needs, warnings)
    print("n3 完成：", by_kind, "需人工查看：", needs)


def write_review_md(df, out_dir, ngram, thresholds, rate, by_kind, needs, warnings):
    """写 review.md（含「删除位置」）和 removed_positions.csv。可单独调用以重生成结论卡片。"""
    pos_md, pos_rows = positions_md(df, ngram)
    if pos_rows:
        with open(os.path.join(out_dir, "removed_positions.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["book_id", "chapter_idx", "dup_flag", "dup_of", "n_chars"])
            w.writeheader()
            w.writerows(pos_rows)
    rng = E.rng_for(3)
    dup_rows = df[df.dup_flag != "none"]
    samples = [f"{r.book_id}#{r.chapter_idx} {r.dup_flag} → {r.dup_of}" for _, r in
               (dup_rows.sample(min(5, len(dup_rows)), random_state=rng.randint(0, 10**6)).iterrows() if len(dup_rows) else [])]
    flagged = int((df.dup_flag != "none").sum())
    leak = int((df.dup_flag == "leak_to_holdout").sum())
    bookdup = int((df.dup_flag == "book_dup").sum())
    E.write_review(out_dir, "n3 三层去重", {
        "章数": len(df), "标记为重复": flagged,
        "按 kind": by_kind, "阈值": thresholds,
        "删除比例": {b: f"{v:.1%}" for b, v in rate.items()},
        "需人工查看": needs or "—",
    }, samples=samples, warnings=warnings,
        extra_md=E.card_md(
            "同一段文字可能在三个地方重复：同一本书存在多个版本（整书级）、相邻章把上一章的段落又贴了一遍（章级）、"
            "训练池里的句子和留出块几乎一模一样（跨集合）。不去重会同时坏两件事：重复文本被训练多次等于变相加权，"
            "模型会背这一段；留出块里的内容如果出现在训练集，val loss 会虚低，看上去泛化很好，其实是看过答案。",
            f"三层各扫一遍，共用同一套字符 {ngram}-gram 表示：① 书级——整书签名两两比，相似度达到 book_sim "
            f"判为同一本书的不同版本；② 章级——字符 {ngram}-gram 加 MinHash（{thresholds.get('num_perm')} 个置换）"
            f"再走 LSH 找近邻，Jaccard ≥ {thresholds.get('sim')} 判重复；③ 训练池对留出集——把留出块也放进索引，"
            "训练章一旦命中留出章就标 leak_to_holdout。命中只写 dup_flag 与 dup_of，不删行。",
            "让进入训练的每一章都是「独一无二且没泄漏」的，同时保留原始行数：删不删由下一张卡片按规则决定，"
            "这一张只负责给出可复核的判定和证据（dup_of 指到具体哪一章）。",
            [("重复判定", f"{len(df)} 章全部视为互不重复", f"标记 {flagged} 章（{flagged / max(1, len(df)):.1%}）"),
             ("按类型", "—", "、".join(f"{k} {v}" for k, v in sorted(by_kind.items(), key=lambda x: -x[1])) or "无"),
             ("训练池泄漏到留出集", "未检查", f"{leak} 章被标 leak_to_holdout"),
             ("整书版本重复", "同书多版本会被当成两本不同的书", f"{bookdup} 章（本次没有多版本）" if bookdup == 0 else f"{bookdup} 章"),
             ("处理方式", "无从判断，只能全留", "只打标记不删行，dup_flag 交给 n4 决定去留"),
             ("需人工查看的书", "—", "、".join(needs) if needs else "无（各书删除比例都低于 5%）")],
            "dup_flag 只影响「能不能进训练」，不影响章号。删除比例超过 5% 的书会进 needs_review——"
            "那不一定是去重错了，也可能是上游切章把空壳章切了出来，要回到 01 看那本书的标题解析。")
        + [""] + pos_md)


if __name__ == "__main__":
    main()
