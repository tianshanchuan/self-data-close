"""n6 追加断言：epoch 偏移、留出章不落进训练窗口、uint32 与 ID 上限、manifest sha256（验收页 n6 行）。"""
import json
import os

import numpy as np
import pandas as pd

import n_common as C
import n_env as E


def test_epoch_offset_is_ctx_over_3():
    """第 k 个 epoch 丢掉开头 k*(ctx//3) 个 token。ctx=64 → 21。"""
    tok = E.get_tokenizer()
    stream = "".join(chr(0x4E00 + i % 200) for i in range(300))
    ids = tok.encode(stream)
    ctx = 64
    w0 = C.pack_windows([stream], tok.encode, tok.eos_id, ctx, 0)
    w1 = C.pack_windows([stream], tok.encode, tok.eos_id, ctx, 1)
    assert w0[0][:5] == ids[:5], "epoch 0 从流首开始"
    assert w1[0][:5] == ids[ctx // 3:ctx // 3 + 5], f"epoch 1 应从第 {ctx // 3} 个 token 开始"
    assert len(w1) <= len(w0)


def test_holdout_chapter_never_in_train_windows(pipe):
    mix = os.path.join(pipe["step"]("06_cpt_mix"), "series")
    man = json.load(open(os.path.join(mix, "manifest.json"), encoding="utf-8"))
    ctx = man["ctx"]
    tok = E.get_tokenizer()
    ch = pd.read_parquet(os.path.join(pipe["step"]("04_filtered"), "chapters.parquet"))
    man_s = json.load(open(os.path.join(pipe["step"]("02_holdout"), "split_manifest.json"), encoding="utf-8"))
    roles = {(c["book_id"], c["chapter_idx"]): c["role"] for c in man_s["chapters"]}
    held = [r for r in ch[ch.book_id == "a01"].itertuples() if roles[("a01", int(r.chapter_idx))] == "val_block"]
    assert held, "a01 应该有 1 个 val_block 章"

    train_text = ""
    for f in man["files"]:
        if not f["name"].startswith("train_e"):
            continue
        arr = np.fromfile(os.path.join(mix, f["name"]), dtype=np.uint32).reshape(-1, ctx)
        assert arr.max() > 65535, "字符分词器的 ID 必须超过 uint16 上限"
        train_text += "\n".join(tok.decode(w) for w in arr) + "\n"
    train_norm = C.normalize_for_match(train_text)

    for r in held:
        assert C.normalize_for_match(r.title) not in train_norm, f"{r.title} 不该出现在训练窗口里"
        assert C.normalize_for_match(r.text) not in train_norm, "留出章的全文不能是任何训练窗口的子串"

    # 对照：同一章必须出现在 val_novel.bin 里，否则说明它被静默丢了
    val = np.fromfile(os.path.join(mix, "val_novel.bin"), dtype=np.uint32).reshape(-1, ctx)
    val_norm = C.normalize_for_match("\n".join(tok.decode(w) for w in val))
    assert C.normalize_for_match(held[0].title) in val_norm


def test_manifest_sha256_matches_files(pipe):
    mix = os.path.join(pipe["step"]("06_cpt_mix"), "series")
    man = json.load(open(os.path.join(mix, "manifest.json"), encoding="utf-8"))
    for f in man["files"]:
        assert f["sha256"] == E.sha256_file(os.path.join(mix, f["name"])), f["name"]
    assert man["split_manifest_sha256"] == json.load(
        open(os.path.join(pipe["step"]("02_holdout"), "split_manifest.json"), encoding="utf-8"))["sha256"]
    assert man["dtype"] == "uint32"
