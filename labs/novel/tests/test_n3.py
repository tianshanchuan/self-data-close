"""n3 追加断言：反例——把测试书的章节原样追加到训练书里，必须标 leak_to_holdout（验收页 n3 行）。"""
import json
import os

import pandas as pd

from conftest import run


def test_n3_leak_to_holdout_counterexample(pipe, fixtures):
    ch = pd.read_parquet(os.path.join(pipe["step"]("01_raw"), "chapters.parquet"))
    src = ch[(ch.book_id == "c01") & (ch.chapter_idx == 3)]
    assert len(src) == 1
    # b01 是 B_train（role 全为 train），把 c01 第 3 章原样作为它的第 13 章
    injected = pd.concat([ch, src.assign(book_id="b01", chapter_idx=13, orig_idx=13, title="第十三章 撞车")],
                         ignore_index=True)
    d = os.path.join(pipe["root"], "leak")
    raw = os.path.join(d, "01_raw")
    os.makedirs(raw, exist_ok=True)
    injected.to_parquet(os.path.join(raw, "chapters.parquet"), index=False)

    books = os.path.join(fixtures, "books.csv")
    env = {"NOVEL_OUT": d, "NOVEL_TOKENIZER": "char"}
    run(["n2_holdout.py", "--chapters", os.path.join(raw, "chapters.parquet"), "--books-csv", books,
         "--val-blocks", "1", "--block-chapters", "1", "--buffer", "1"], env=env)
    run(["n3_dedup.py", "--chapters", os.path.join(raw, "chapters.parquet"),
         "--manifest", os.path.join(d, "02_holdout", "split_manifest.json"), "--books-csv", books,
         "--ngram", "5", "--num-perm", "128", "--sim", "0.8", "--book-sim", "0.5"], env=env)

    out = pd.read_parquet(os.path.join(d, "03_dedup", "chapters.parquet"))
    row = out[(out.book_id == "b01") & (out.chapter_idx == 13)]
    assert len(row) == 1
    assert row.dup_flag.iloc[0] == "leak_to_holdout", "训练章与留出章完全相同必须判泄漏"
    assert "c01" in str(row.dup_of.iloc[0])
    # 其余章节不受影响
    assert set(out[out.book_id != "a01_dup"].dup_flag) == {"none", "leak_to_holdout"}
    rep = json.load(open(os.path.join(d, "03_dedup", "report.json"), encoding="utf-8"))
    assert rep["removed_by_kind"].get("leak_to_holdout", 0) == 1
