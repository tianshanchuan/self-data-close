"""n1 追加断言：同一输入重跑，sha256 完全一致（验收页 n1 行最后一条）。"""
import os

import pandas as pd

from conftest import run


def test_n1_rerun_sha256_stable(pipe, fixtures):
    books = os.path.join(fixtures, "books.csv")
    outs = []
    for name in ("rerun_a", "rerun_b"):
        d = os.path.join(pipe["root"], name)
        run(["n1_ingest.py", "--books-csv", books], env={"NOVEL_OUT": d, "NOVEL_TOKENIZER": "char"})
        outs.append(d)

    main = pd.read_parquet(os.path.join(pipe["step"]("01_raw"), "chapters.parquet"))
    for d in outs:
        df = pd.read_parquet(os.path.join(d, "01_raw", "chapters.parquet"))
        assert list(df.book_id) == list(main.book_id)
        assert list(df.sha256) == list(main.sha256), "重跑后每章 sha256 必须与主流程一致"
        assert list(df.text) == list(main.text)

    # removed.jsonl 也必须逐字节一致
    a = open(os.path.join(outs[0], "01_raw", "removed.jsonl"), encoding="utf-8").read()
    b = open(os.path.join(outs[1], "01_raw", "removed.jsonl"), encoding="utf-8").read()
    assert a == b
    assert a == open(os.path.join(pipe["step"]("01_raw"), "removed.jsonl"), encoding="utf-8").read()
