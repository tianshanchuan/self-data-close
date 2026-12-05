"""n4 追加断言：反例——英文占多数判 low_cjk，不足 50 字判 too_short（验收页 n4 行）。"""
import json
import os

import pandas as pd

from conftest import run


def test_n4_low_cjk_and_too_short_counterexamples(pipe):
    ch = pd.read_parquet(os.path.join(pipe["step"]("03_dedup"), "chapters.parquet"))
    base = ch[(ch.book_id == "a01") & (ch.chapter_idx == 1)]
    assert len(base) == 1
    en = "The quick brown fox jumps over the lazy dog. " * 6          # 约 270 字符，汉字 0
    zh = "他走了。"                                                    # 4 字，低于 --min-chars 50
    injected = pd.concat([ch,
                          base.assign(chapter_idx=90, orig_idx=90, title="第90章 英文", text=en, n_chars=len(en)),
                          base.assign(chapter_idx=91, orig_idx=91, title="第91章 极短", text=zh, n_chars=len(zh))],
                         ignore_index=True)
    d = os.path.join(pipe["root"], "filter_edge")
    os.makedirs(os.path.join(d, "03_dedup"), exist_ok=True)
    injected.to_parquet(os.path.join(d, "03_dedup", "chapters.parquet"), index=False)

    run(["n4_filter.py", "--chapters", os.path.join(d, "03_dedup", "chapters.parquet"),
         "--min-cjk", "0.6", "--min-chars", "50"], env={"NOVEL_OUT": d, "NOVEL_TOKENIZER": "char"})
    out = pd.read_parquet(os.path.join(d, "04_filtered", "chapters.parquet"))

    def reason(chapter_idx):
        r = out[(out.book_id == "a01") & (out.chapter_idx == chapter_idx)]
        assert len(r) == 1
        return r.iloc[0]

    assert reason(90).drop_reason == "low_cjk" and not bool(reason(90).keep)
    assert reason(91).drop_reason == "too_short" and not bool(reason(91).keep)
    # 原有 60 章仍然全部保留
    normal = out[out.chapter_idx < 90]
    assert int(normal.keep.sum()) == 60
    rep = json.load(open(os.path.join(d, "04_filtered", "report.json"), encoding="utf-8")) \
        if os.path.exists(os.path.join(d, "04_filtered", "report.json")) else None
    if rep is not None:
        assert rep["by_reason"].get("low_cjk") == 1 and rep["by_reason"].get("too_short") == 1
