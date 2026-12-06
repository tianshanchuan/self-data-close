#!/usr/bin/env python3
"""n6 CPT 配比与打包：小说窗口与 Replay 窗口按 8:2 混合，每个 epoch 一个 train_e{k}.bin（uint32）。

用法：python n6_cpt_mix.py --chapters 04_filtered/chapters.parquet --manifest 02_holdout/split_manifest.json \
        --replay-file replay/replay.txt --recipe series --ctx 4096 --epochs 3 [--replay-ratio 0.2]
recipe：single_book 只用 A 组第一本；series 用 A 组全部；no_replay 同 series 但不混 Replay。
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

NOVEL_PER_GROUP = 8
REPLAY_PER_GROUP = 2
DTYPE = np.uint32


def chapter_streams(chapters, roles, book_ids):
    """每本书单独拼流（窗口不跨书）。roles 是 {(book, idx): role}。"""
    streams = {}
    for bid in book_ids:
        sub = chapters[chapters.book_id == bid].sort_values("chapter_idx")
        pairs = [(r.title, r.text) for r in sub.itertuples()]
        rl = [roles[(bid, int(i))] for i in sub.chapter_idx]
        streams[bid] = (C.build_streams(pairs, rl), pairs, rl)
    return streams


def windows_for_role(streams_list, epoch, ctx, tok):
    return C.pack_windows(streams_list, tok.encode, tok.eos_id, ctx, epoch)


def val_windows(chapters, roles, book_ids, ctx, tok):
    """验证窗口：按书把 val_block 章节拼成一条流（章间补 EOS）再切 ctx 窗口。

    不能逐章切：本项目 val_block 每块只有 2 章，单章 3~4.5k 字（约 2.5~3.2k token），
    逐章 pack 会把所有不足 ctx 的章整段丢掉，val_novel.bin 变成 0 个窗口，
    CPT 就失去了选 checkpoint 的唯一依据（n9 只能退回最后一步的权重）。
    """
    out = []
    for bid in book_ids:
        sub = chapters[chapters.book_id == bid].sort_values("chapter_idx")
        ids = []
        for r in sub.itertuples():
            if roles[(bid, int(r.chapter_idx))] == "val_block":
                ids.extend(tok.encode(r.title + "\n\n" + r.text))
                ids.append(tok.eos_id)
        for i in range(len(ids) // ctx):
            out.append(ids[i * ctx:(i + 1) * ctx])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chapters")  # 位置参数1：第一上游（IN_CHAPTERS）
    ap.add_argument("manifest")  # 位置参数2：第二上游（IN_MANIFEST）
    ap.add_argument("replay_file")  # 位置参数3：第三上游（IN_REPLAY），argparse 自动把中横线转下划线，位置参数名用下划线写法
    ap.add_argument("--recipe", choices=["single_book", "series", "no_replay"], default="series")
    ap.add_argument("--replay-ratio", type=float, default=0.2)
    ap.add_argument("--ctx", type=int, default=E.CTX)
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    print("n6 参数：" + json.dumps(vars(a), ensure_ascii=False))
    started = time.time()
    tok = E.get_tokenizer()
    out_dir = a.out or os.path.join(E.STEP["06_cpt_mix"], a.recipe)
    os.makedirs(out_dir, exist_ok=True)
    if not (1 <= a.epochs <= 3):
        raise E.Exit2("epochs 必须在 1 到 3 之间")
    man = json.load(open(a.manifest, encoding="utf-8"))
    roles = {(c["book_id"], c["chapter_idx"]): c["role"] for c in man["chapters"]}
    groups = {b["book_id"]: b["group"] for b in man["books"]}
    chapters = pd.read_parquet(a.chapters)
    chapters = chapters[chapters.keep]
    a_all = sorted(b for b, g in groups.items() if g == "A")
    # 只保留仍有「保留且 role=train」章节的 A 组书（被去重整本删除的书不参与）
    a_books = [b for b in a_all if ((chapters.book_id == b) & chapters.apply(
        lambda r: roles.get((r.book_id, int(r.chapter_idx))) == "train", axis=1)).any()]
    skipped = sorted(set(a_all) - set(a_books))
    if not a_books:
        raise E.Exit2("没有可用于 CPT 的 A 组书")
    if a.recipe == "single_book":
        a_books = a_books[:1]
    streams = chapter_streams(chapters, roles, a_books)

    replay_lines = [l for l in open(a.replay_file, encoding="utf-8").read().split("\n") if l.strip()]
    use_replay = a.recipe != "no_replay"
    # 空 replay 会让每个 batch 凑不出 8:2 的组，实际配比变成 0，manifest 里的 achieved_ratio 就假了。
    # 与其产出一份配比错误的 .bin，不如在这里明确报参数错误（退出码 2）。
    if use_replay and not replay_lines:
        raise E.Exit2(f"replay 语料是空的：{a.replay_file}。每行放一段中文通用语料，"
                      f"或用 --recipe no_replay 明确做「不混 Replay」的对照")
    n_val = max(1, int(round(0.05 * len(replay_lines))))
    replay_train = "\n".join(replay_lines[:-n_val])
    replay_val = "\n".join(replay_lines[-n_val:])

    # 每个 epoch 的窗口
    book_token_counts = {}
    replay_cycles = 0
    files, counts = [], {}
    total_mixed_replay = 0
    total_windows_epoch0 = 0
    for ep in range(a.epochs):
        novel_all = []
        for bid in a_books:
            s_list, _, _ = streams[bid]
            w = windows_for_role(s_list, ep, a.ctx, tok)
            novel_all.extend(w)
            book_token_counts.setdefault(bid, sum(len(s) for s in s_list))
        rng = random.Random(E.DATA_SEED + ep)
        rng.shuffle(novel_all)
        if use_replay:
            pool = C.pack_windows([replay_train], tok.encode, tok.eos_id, a.ctx, ep)
            # 按比例：每 8 个小说窗口配 2 个回放窗口；回放不够就循环（计入 replay_cycles）
            need = (len(novel_all) // NOVEL_PER_GROUP) * REPLAY_PER_GROUP
            if not pool:
                raise E.Exit2("Replay 语料比一个窗口还短")
            rep = []
            while len(rep) < need:
                rep.extend(pool)
                replay_cycles += 1 if len(rep) < need else 0
            rep = rep[:need]
            rng.shuffle(rep)
        else:
            rep = []
        n_groups = len(novel_all) // NOVEL_PER_GROUP if use_replay else 0
        seq = []
        if use_replay:
            for g in range(n_groups):
                grp = novel_all[g * NOVEL_PER_GROUP:(g + 1) * NOVEL_PER_GROUP] + rep[g * REPLAY_PER_GROUP:(g + 1) * REPLAY_PER_GROUP]
                rng.shuffle(grp)
                seq.extend(grp)
            total_mixed_replay += len(rep)
        else:
            seq = novel_all
        if ep == 0:
            total_windows_epoch0 = len(seq)
        arr = np.array([t for w in seq for t in w], dtype=DTYPE) if seq else np.zeros(0, dtype=DTYPE)
        if arr.size and int(arr.max()) >= 2 ** 32:
            raise E.Exit2("token ID 超过 uint32 上限")
        path = os.path.join(out_dir, f"train_e{ep}.bin")
        arr.tofile(path)
        files.append({"name": f"train_e{ep}.bin", "sha256": E.sha256_file(path), "n_tokens": int(arr.size), "n_windows": len(seq)})
        counts[f"train_e{ep}"] = len(seq)
        print(f"epoch {ep}: 小说窗口 {len(novel_all)}，混合后 {len(seq)}，回放 {len(rep)}")

    # 验证集
    val_nov = val_windows(chapters, roles, a_books, a.ctx, tok)
    val_rep = C.pack_windows([replay_val], tok.encode, tok.eos_id, a.ctx, 0)
    for name, ws in (("val_novel.bin", val_nov), ("val_replay.bin", val_rep)):
        arr = np.array([t for w in ws for t in w], dtype=DTYPE)
        path = os.path.join(out_dir, name)
        arr.tofile(path)
        files.append({"name": name, "sha256": E.sha256_file(path), "n_tokens": int(arr.size), "n_windows": len(ws)})
        counts[name] = len(ws)

    mf = {"tokenizer": tok.name, "vocab_size": int(tok.vocab_size), "dtype": "uint32", "ctx": a.ctx,
          "epochs": a.epochs, "recipe": a.recipe, "books": [{"book_id": b, "n_tokens": int(book_token_counts[b])} for b in a_books],
          "files": files,
          "replay": {"source": a.replay_file, "n_lines": len(replay_lines), "val_lines": n_val, "replay_cycles": replay_cycles},
          "achieved_ratio": round(total_mixed_replay / max(1, total_windows_epoch0 * a.epochs), 4) if use_replay else 0.0,
          "seed": E.DATA_SEED, "split_manifest_sha256": man["sha256"]}
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(mf, f, ensure_ascii=False, indent=1)
    warns = []
    if replay_cycles:
        warns.append(f"replay 循环 {replay_cycles} 次：语料不够 8:2 不循环，同一批文本被重复使用，"
                     "等于给 replay 变相加权；把 replay 目标字数调大后重跑 00_replay")
    if skipped:
        warns.append(f"跳过 A 组书（无保留训练章）：{skipped}")
    if not val_nov:
        warns.append("val_novel.bin 是空的：留出块凑不出一个窗口，CPT 无法按验证损失选 checkpoint")
    E.write_summary(out_dir, "n6_cpt_mix", True, started, vars(a),
                    [{"path": a.chapters, "sha256": E.sha256_file(a.chapters)}],
                    [{"path": os.path.join(out_dir, f["name"]), "sha256": f["sha256"]} for f in files],
                    counts, warns)
    E.write_review(out_dir, "n6 CPT 打包", {
        "recipe": a.recipe, "ctx": a.ctx, "epochs": a.epochs, "窗口数": counts,
        "A 组书": ", ".join(a_books), "被去重删除的 A 组书": ", ".join(skipped) or "无",
        "replay 行数": len(replay_lines), "replay 循环次数": replay_cycles,
        "实际混入比例": mf["achieved_ratio"], "uint32 dtype": mf["dtype"],
        "split_manifest_sha256": man["sha256"][:16] + "…",
    }, [f"{f['name']}: {f['n_windows']} 窗口 / {f['n_tokens']} token / sha256 {f['sha256'][:16]}…" for f in files],
        warns)
    print("n6 完成：", counts, "→", out_dir)


if __name__ == "__main__":
    main()
