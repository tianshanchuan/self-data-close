#!/usr/bin/env python3
"""n2 角色分配与留出：按 books.csv 的 group 给每章定 role，A 组书按 assign_roles 切留出块，写 split_manifest.json。

用法：python n2_holdout.py --chapters 01_raw/chapters.parquet --books-csv books.csv [--val-blocks 2 --block-chapters 2 --buffer 1]
"""
import argparse
import csv
import json
import os
import time

import pandas as pd

import n_env as E
import n_common as C

GROUP_ROLE = {"B_train": "train", "B_dev": "dev", "C_test": "test", "C_ood": "ood"}
ROLE_CODE = {"train": "T", "val_block": "V", "buffer": "B", "dev": "D", "test": "S", "ood": "O"}
ROLE_NAME = {v: k for k, v in ROLE_CODE.items()}

# 每个角色的用途，写进 review.md 让看报告的人不用翻代码
ROLE_DOC = [
    ("train", "CPT 训练语料：n6 按书拼流、切成 4096 token 窗口，n9 只读这些窗口"),
    ("val_block", "训练中选点：每个 eval 点算 val_novel_loss，按最低点留 best checkpoint"),
    ("buffer", "隔断上下文：既不进训练也不当验证集，挡住留出块两侧的重叠上下文"),
    ("dev", "SFT 验证与早停：每个 epoch 在 dev.jsonl 上算字段准确率，据此保留最好的 adapter；也用于跨实验调参"),
    ("test", "最终报数：只在最后一次用，不参与任何决策"),
    ("ood", "测泛化：换作者换题材的整本书，看是学到能力还是记住文本"),
]

# (group, role) → 这本书这一段章在训练流程里进哪个阶段
STAGE_OF = {
    ("A", "train"): "CPT 训练",
    ("A", "val_block"): "CPT 验证（选 best）",
    ("A", "buffer"): "不参与（隔离带）",
    ("B_train", "train"): "SFT 训练 + DPO 出题池",
    ("B_dev", "dev"): "SFT 早停 + DPO 评测",
    ("C_test", "test"): "最终评测",
    ("C_ood", "ood"): "泛化评测",
}

# 阶段 / 脚本 / 谁参与 / 唯一主指标 / 护栏
STAGE_DOC = [
    ("CPT", "n6 打包 · n9 训练", "完美世界、遮天的 train 章",
     "val_novel_loss：留出块上预测下一个 token 的交叉熵",
     "CMMLU 掉不超过 2 点；知识探针答对率涨 10 点"),
    ("SFT", "n7 造样本 · n10 训练", "神墓的 train 章训练，长生界做早停",
     "状态字段准确率 field_acc：程序逐字段比对状态表",
     "格式合规率；远距离格子不退化"),
    ("DPO", "n11", "神墓的 train 章出题",
     "冲突率低于 SFT 版且 field_acc 不低于它；对 SFT 版胜率 ≥ 60%",
     "长度偏差 q_len_only"),
    ("最终", "n12", "搜神记 + 蛮荒记 test，鬼吹灯 ood",
     "test 的 field_acc（95% 置信区间不含 0）",
     "ood 掉点幅度；叙事一致率"),
]


def validate_chapters(df, books):
    """Ensure n2 consumes exactly the chapters produced by n1."""
    E.require_columns(df, ["book_id", "chapter_idx", "text"], "n1 chapters.parquet ")
    book_ids = [b.get("book_id", "") for b in books]
    if len(book_ids) != len(set(book_ids)):
        raise E.Exit2("books.csv 的 book_id 重复")
    actual_ids = set(df.book_id.astype(str))
    expected_ids = set(book_ids)
    if actual_ids != expected_ids:
        missing = sorted(expected_ids - actual_ids)
        extra = sorted(actual_ids - expected_ids)
        detail = []
        if missing:
            detail.append("缺少 " + ", ".join(missing))
        if extra:
            detail.append("多出 " + ", ".join(extra))
        raise E.Exit2("n1 章节与 books.csv 不一致：" + "；".join(detail))
    keys = list(zip(df.book_id.astype(str), df.chapter_idx.astype(int)))
    if len(keys) != len(set(keys)):
        raise E.Exit2("n1 chapters.parquet 存在重复的 book_id + chapter_idx")
    for bid in book_ids:
        idx = sorted(df.loc[df.book_id == bid, "chapter_idx"].astype(int).tolist())
        if idx != list(range(1, len(idx) + 1)):
            raise E.Exit2(f"{bid} 的 chapter_idx 不连续，不能生成稳定留出 manifest")
    if df.text.isna().any() or not df.text.map(lambda x: isinstance(x, str)).all():
        raise E.Exit2("n1 chapters.parquet 的 text 含空值或非字符串")


def load_books(path):
    E.require_file(path, "books.csv ")
    try:
        books = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    except (OSError, UnicodeError) as e:
        raise E.Exit2(f"books.csv 无法读取：{e}")
    if not books:
        raise E.Exit2("books.csv 为空")
    missing = [c for c in ("book_id", "group") if c not in books[0]]
    if missing:
        raise E.Exit2("books.csv 缺少字段：" + ", ".join(missing))
    return books


def role_text(s):
    """把 T/V/B/D/S/O 角色串压成可读的计数，避免 summary/review 里出现一大片字母。"""
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    parts = []
    for code in ("T", "V", "B", "D", "S", "O"):
        if counts.get(code):
            parts.append(f"{ROLE_NAME[code]}×{counts[code]}")
    return ", ".join(parts) or "无章节"


def roles_md(manifest, roles_count):
    """（旧版，保留兼容）按角色汇总用途。"""
    lines = ["## 六个角色分别干什么", "",
             "| 角色 | 章数 | 用途 |", "| --- | --- | --- |"]
    for role, use in ROLE_DOC:
        lines.append(f"| {role} | {roles_count.get(role, 0)} | {use} |")
    return lines


def books_md(manifest, titles):
    """review.md 的「书 × 角色 × 阶段」表：每本书的每一段章到底进哪个阶段。"""
    per = {}
    for c in manifest.get("chapters", []):
        d = per.setdefault(c["book_id"], {})
        d[c["role"]] = d.get(c["role"], 0) + 1
    order = {"train": 0, "val_block": 1, "buffer": 2, "dev": 3, "test": 4, "ood": 5}
    books = manifest.get("books", [])
    num = "一二三四五六七八九十"[len(books) - 1] if 1 <= len(books) <= 10 else str(len(books))
    lines = [f"## {num}本书分别进哪个阶段", "",
             "| 书 | 组 | 角色 | 章数 | 进入的阶段 |", "| --- | --- | --- | --- | --- |"]
    for b in books:
        bid, group = b["book_id"], b["group"]
        label = f"{bid} {titles.get(bid, '')}".strip()
        for role, n in sorted(per.get(bid, {}).items(), key=lambda kv: order.get(kv[0], 9)):
            lines.append(f"| {label} | {group} | {role} | {n} | {STAGE_OF.get((group, role), '—')} |")
    lines += ["", "角色速查：train 进训练；val_block 同书切块验证；buffer 隔离带；dev 早停；test 最终报数；ood 换书泛化。"]
    return lines


def blocks_md(manifest, params):
    """review.md 的「怎么切块」段落：规则 + 可直接翻回去核对的章序号。"""
    pos = {}
    for c in manifest.get("chapters", []):
        if c["role"] in ("val_block", "buffer"):
            pos.setdefault(c["book_id"], {"val_block": [], "buffer": []})[c["role"]].append(int(c["chapter_idx"]))
    n_books = len(manifest.get("books", []))
    n_a = len({c["book_id"] for c in manifest.get("chapters", []) if c["role"] in ("val_block", "buffer")})
    vb = params.get("val_blocks")
    bc = params.get("block_chapters")
    bf = params.get("buffer")
    lines = ["## 怎么切块", "",
             f"- A 组（{n_a} 本，要拿去训练的书）切块：以 sha256(book_id) 播种，在全书 20%–90% 的区间里取 {vb} 段"
             f"互不相邻的连续 {bc} 章做 val_block，每段前后各 {bf} 章设 buffer。",
             f"- 其余 {n_books - n_a} 本整本归一个角色，不切块。",
             "- 块位置只由 book_id 和参数决定，同样的书单重跑一定落在同一处。",
             "- A 组切块、B/C 组整本，是因为留出目的不同：A 组要拿 99% 以上的章去训练，只能用小块做同分布验证；"
             "B/C 组同书的人物、设定、文风高度自相关，同书只要留一章在训练集分数就偏高，必须整本切。",
             "- buffer 不是保险是必需：n6 把整本书拼成一条连续流再切 4096 token 窗口，留出块的相邻章常与块内共享场景，"
             "不隔开的话模型等于「看过」上下文，val loss 会虚低。", ""]
    if not pos:
        lines.append("无 A 组书，未切块。")
        return lines
    lines += ["| 书 | val_block（评测用） | buffer（不训不评） |", "| --- | --- | --- |"]
    for bid in sorted(pos):
        d = pos[bid]
        lines.append(f"| {bid} | {C.compress_ranges(d['val_block']) or '—'} | {C.compress_ranges(d['buffer']) or '—'} |")
    return lines


def stages_md():
    """review.md 的「阶段 × 唯一衡量」段落。"""
    lines = ["## 每个阶段唯一的衡量方式", "",
             "| 阶段 | 脚本 | 谁参与 | 唯一主指标 | 护栏 |", "| --- | --- | --- | --- | --- |"]
    for stage, script, who, metric, guard in STAGE_DOC:
        lines.append(f"| {stage} | {script} | {who} | {metric} | {guard} |")
    lines += ["", "**没有「写得好不好」这一项。** CPT 只量下一个词猜得准不准；SFT / DPO 只量状态表字段对不对"
              "（程序逐字段比对，不用人看）；最终只量换一本书还能不能答对。续写文本只是载体，判分永远落在可程序比对的字段上。"]
    return lines


def build_manifest(chapters_df, books, val_blocks, block_chapters, buffer):
    """返回 (manifest 字典, 每本书的角色串)。所有角色只取决于参数和输入章节表。"""
    chapter_rows, book_rows, strings = [], [], {}
    for b in books:
        bid, group = b["book_id"], b["group"]
        if group not in ("A",) and group not in GROUP_ROLE:
            raise E.Exit2(f"{bid} 的 group={group} 不合法")
        sub = chapters_df[chapters_df.book_id == bid].sort_values("chapter_idx")
        n = len(sub)
        if group == "A":
            try:
                roles = C.assign_roles(bid, "A", n, val_blocks, block_chapters, buffer)
            except ValueError as e:
                raise E.Exit2(str(e))
        else:
            roles = [GROUP_ROLE[group]] * n
        strings[bid] = "".join(ROLE_CODE[r] for r in roles)
        book_rows.append({"book_id": bid, "group": group, "n_chapters": n})
        for idx, r in zip(sub.chapter_idx, roles):
            chapter_rows.append({"book_id": bid, "chapter_idx": int(idx), "role": r})
    params = {"val_blocks": val_blocks, "block_chapters": block_chapters, "buffer": buffer}
    manifest = {"version": 1, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "params": params,
                "books": book_rows, "chapters": chapter_rows}
    manifest["sha256"] = E.sha256_json({"params": params, "books": book_rows, "chapters": chapter_rows})
    return manifest, strings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chapters")  # 改为位置参数：卡片侧把上游版本解析结果作为第一个命令行参数传入（IN_CHAPTERS）
    ap.add_argument("--books-csv", required=True)
    ap.add_argument("--val-blocks", type=int, default=2)
    ap.add_argument("--block-chapters", type=int, default=2)
    ap.add_argument("--buffer", type=int, default=1)
    ap.add_argument("--strict-lineage", action="store_true", help="要求上游 n1 summary 与产物指纹一致")
    ap.add_argument("--out", default=E.STEP["02_holdout"])
    a = ap.parse_args()
    started = time.time()
    E.require_file(a.chapters, "章节输入 ")
    E.verify_upstream_summary(a.chapters, "n1_ingest", a.strict_lineage)
    books = load_books(a.books_csv)
    os.makedirs(a.out, exist_ok=True)
    print("n2 参数：" + json.dumps(vars(a), ensure_ascii=False))
    df = pd.read_parquet(a.chapters)
    validate_chapters(df, books)
    manifest, strings = build_manifest(df, books, a.val_blocks, a.block_chapters, a.buffer)
    path = os.path.join(a.out, "split_manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    roles_count = pd.Series([c["role"] for c in manifest["chapters"]]).value_counts().to_dict()
    E.write_summary(a.out, "n2_holdout", True, started, dict(vars(a)),
                    [{"path": a.chapters, "sha256": E.sha256_file(a.chapters)},
                     {"path": a.books_csv, "sha256": E.sha256_file(a.books_csv)}],
                    [{"path": path, "sha256": E.sha256_file(path)}],
                    {"books": len(books), "roles": roles_count}, [f"{k}: {role_text(v)}" for k, v in strings.items()])
    write_review_md(manifest, len(books), vars(a), a.out, strings, roles_count,
                    titles={b["book_id"]: b.get("title", "") for b in books})
    for k, v in strings.items():
        print(f"{k:10s} {role_text(v)}")
    print("split_manifest.json sha256", manifest["sha256"])


def write_review_md(manifest, n_books, params, out_dir, strings, roles_count, titles=None):
    """写 review.md（书 × 角色 × 阶段 + 切块规则 + 唯一衡量）。可单独调用以重生成结论卡片。"""
    total = len(manifest["chapters"])
    a_books = sorted({c["book_id"] for c in manifest["chapters"] if c["role"] == "val_block"})
    E.write_review(out_dir, "n2 角色分配与留出块", {
        "书数": n_books, "章数": total,
        "参数": f"{params.get('val_blocks')} 块 × {params.get('block_chapters')} 章，两侧各缓冲 {params.get('buffer')} 章",
        "角色分布": " · ".join(f"{k}={roles_count.get(k, 0)}" for k in ("train", "val_block", "buffer", "dev", "test", "ood")),
        "manifest sha256": manifest["sha256"][:16] + "…",
    }, warnings=[],
        extra_md=E.card_md(
            f"{total} 章如果混在一起随机划分训练和验证，会同时坏两件事：同一本书的相邻章几乎同文，"
            "验证集里只要落进一章，它旁边的章就在训练集里，模型等于「看过答案」，val loss 会虚低；"
            "反过来，CPT、SFT、DPO、最终评测要用不同的书，混着用就分不清提升到底来自哪个阶段。",
            "按 books.csv 的 group 给每章定 role：A 组（要拿去训练的书）用 sha256(book_id) 播种，"
            f"在全书 20%~90% 的区间取 {params.get('val_blocks')} 段互不相邻的连续 {params.get('block_chapters')} 章做 val_block，"
            f"每段前后各 {params.get('buffer')} 章设 buffer；B/C 组整本归一个角色。"
            "最后写 split_manifest.json，把每章的 role、块位置、切块参数和整体 sha256 一起冻结。",
            "让「训练能读的」和「评测才读的」在物理上不重叠，并且划分可复现——同一份书单重跑，块一定落在同一处，"
            "这样今天的结果才能和下周的结果比。",
            [("章节身份", f"{total} 章没有任何 role 标签", "六类角色齐备：" + " · ".join(f"{k}={roles_count.get(k, 0)}" for k in ("train", "val_block", "buffer", "dev", "test", "ood"))),
             ("训练与评测的边界", "不存在，全凭脚本自己挑", f"{len(a_books)} 本 A 组书切块留出，其余整本隔离"),
             ("CPT 验证信号", "无（只能用训练 loss 猜）", f"val_block {roles_count.get('val_block', 0)} 章，buffer {roles_count.get('buffer', 0)} 章挡住上下文"),
             ("可复现性", "重跑可能落到别的位置", "块位置只由 book_id 与参数决定，重跑落点相同"),
             ("版本凭据", "无", f"split_manifest.json，sha256 {manifest['sha256'][:16]}…")],
            "角色划分一改，后面所有指标都不能和旧结果比；换书单或改块参数后，必须从头重跑 03~05。")
        + [""] + books_md(manifest, titles or {}) + [""] + blocks_md(manifest, params)
        + [""] + stages_md())


if __name__ == "__main__":
    main()
