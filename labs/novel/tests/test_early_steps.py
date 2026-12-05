"""n1~n7 的锁定值（验收页第五节的 n1 到 n7 行）。

这些数字来自验收页「已锁定的数字」，实现改动导致偏离必须当失败处理。
"""
import json
import os

import pandas as pd

from conftest import load_jsonl


def test_n0_baseline_fields(pipe):
    b = json.load(open(os.path.join(pipe["step"]("00_baseline"), "baseline.json"), encoding="utf-8"))
    assert set(b) >= {"tokenizer", "books", "general", "env"}
    assert set(b["env"]) == {"torch", "transformers", "device", "flash_attn", "bitsandbytes", "lake", "qwen3_loads"}
    assert b["tokenizer"]["chars_per_token"] == 1.0          # 字符级分词器
    assert b["env"]["qwen3_loads"] is None                   # --no-model 时不下结论


def test_n0_probe_quotes_are_substrings(pipe, fixtures):
    probes = load_jsonl(os.path.join(pipe["step"]("00_baseline"), "probes.jsonl"))
    assert probes, "没有生成任何探针"
    ch = pd.read_parquet(os.path.join(pipe["step"]("01_raw"), "chapters.parquet"))
    for p in probes:
        text = ch[(ch.book_id == p["book_id"]) & (ch.chapter_idx == p["chapter_idx"])].text.iloc[0]
        assert p["source_quote"] in text, p["probe_id"]
        assert p["answer"] in p["source_quote"]


def test_n1_clean_books_have_12_chapters(pipe):
    ch = pd.read_parquet(os.path.join(pipe["step"]("01_raw"), "chapters.parquet"))
    for bid in ("a01", "b01", "b02", "b03", "c01"):
        sub = ch[ch.book_id == bid]
        assert len(sub) == 12, bid
        assert list(sub.chapter_idx) == list(range(1, 13)), bid
        for r in sub.itertuples():
            assert r.text.strip() and not r.text.startswith(r.title), bid


def test_n1_dirty_book_cleaning(pipe, fixtures):
    """脏书 d01：广告行 1、样板行 5、作者的话整章 1、繁体转简体；d02 与 d01 逐字相同。"""
    out = pipe["step"]("01_raw")
    rem = load_jsonl(os.path.join(out, "removed.jsonl"))
    # 把脏书单独跑一遍（主流程的 books.csv 里没有它）
    import subprocess
    from conftest import PY, LAB, run
    d = os.path.join(pipe["root"], "dirty")
    os.makedirs(os.path.join(d, "books"), exist_ok=True)
    import shutil
    for f in ("d01.txt", "d02.txt"):
        shutil.copy(os.path.join(fixtures, "dirty", f), os.path.join(d, "books", f))
    with open(os.path.join(d, "books.csv"), "w", encoding="utf-8") as f:
        f.write("book_id,title,group,series,file,edition_note\n")
        f.write("d01,d01,A,s,books/d01.txt,\n")
        f.write("d02,d02,A,s,books/d02.txt,\n")
    env = {"NOVEL_OUT": os.path.join(d, "out"), "NOVEL_TOKENIZER": "char"}
    run(["n1_ingest.py", "--books-csv", os.path.join(d, "books.csv")], env=env)
    ch = pd.read_parquet(os.path.join(d, "out", "01_raw", "chapters.parquet"))
    rem = load_jsonl(os.path.join(d, "out", "01_raw", "removed.jsonl"))
    d01 = ch[ch.book_id == "d01"]
    d02 = ch[ch.book_id == "d02"]
    assert len(d01) == 11, "第 7 章「请假条」应整章删除"
    assert 7 not in set(d01.orig_idx)
    kinds = pd.Series([r["kind"] for r in rem if r["book_id"] == "d01"]).value_counts().to_dict()
    assert kinds == {"boilerplate_line": 5, "ad_line": 1, "author_note_chapter": 1}, kinds
    assert list(d01.text) == list(d02.text), "GB18030 版本与 UTF-8 版本清洗后应逐字相同"
    assert "這座古寺" not in "\n".join(d01.text), "繁体应转简体"


def test_n2_roles_locked(pipe):
    man = json.load(open(os.path.join(pipe["step"]("02_holdout"), "split_manifest.json"), encoding="utf-8"))
    m = {"train": "T", "val_block": "V", "buffer": "B", "dev": "D", "test": "S", "ood": "O"}
    got = {}
    for r in man["chapters"]:
        got.setdefault(r["book_id"], []).append((r["chapter_idx"], r["role"]))
    s = {b: "".join(m[r] for _, r in sorted(v)) for b, v in got.items()}
    assert s["a01"] == "TTTTTTTTBVBT"
    assert s["a01_dup"] == "TTTTTBVBTTTT"
    assert s["b01"] == "T" * 12 and s["b02"] == "T" * 12
    assert s["b03"] == "D" * 12 and s["c01"] == "S" * 12


def test_n3_book_dup_removed(pipe):
    ch = pd.read_parquet(os.path.join(pipe["step"]("03_dedup"), "chapters.parquet"))
    dup = ch[ch.book_id == "a01_dup"]
    assert len(dup) == 12 and set(dup.dup_flag) == {"book_dup"}
    assert set(dup.dup_of) == {"a01"}
    assert set(ch[ch.book_id != "a01_dup"].dup_flag) == {"none"}
    rep = json.load(open(os.path.join(pipe["step"]("03_dedup"), "report.json"), encoding="utf-8"))
    assert rep["removal_rate_by_book"]["a01_dup"] == 1.0
    assert "a01_dup" in rep["needs_review"]


def test_n4_all_kept(pipe):
    ch = pd.read_parquet(os.path.join(pipe["step"]("04_filtered"), "chapters.parquet"))
    live = ch[ch.dup_flag == "none"]
    assert len(live) == 60 and set(live.keep)


def test_n5_segments_and_ledger_locked(pipe):
    seg = pd.read_parquet(os.path.join(pipe["step"]("05_ledger"), "segments.parquet"))
    led = pd.read_parquet(os.path.join(pipe["step"]("05_ledger"), "ledger.parquet"))
    assert seg.groupby("book_id").size().to_dict() == {"a01": 21, "b01": 21, "b02": 21, "b03": 20, "c01": 21}
    assert led.groupby("book_id").size().to_dict() == {"a01": 54, "b01": 57, "b02": 48, "b03": 63, "c01": 60}
    assert set(led.agree) == {True} and not led.uncertain.any()


def test_n6_windows_locked(pipe):
    d = pipe["step"]("06_cpt_mix")
    man = json.load(open(os.path.join(d, "series", "manifest.json"), encoding="utf-8"))
    got = {f["name"]: f["n_windows"] for f in man["files"]}
    assert got["train_e0.bin"] == 20 and got["train_e1.bin"] == 20 and got["train_e2.bin"] == 20
    assert got["val_novel.bin"] == 2 and got["val_replay.bin"] == 21
    assert man["dtype"] == "uint32" and man["ctx"] == 64


def test_n7_samples(pipe):
    d = pipe["step"]("07_sft_build")
    train = load_jsonl(os.path.join(d, "train.jsonl"))
    assert train
    from n_common import parse_completion, parse_state_table
    for r in train:
        if r["mode"] == "no_state":
            assert "【状态表】" not in r["prompt"]
        else:
            assert parse_state_table(r["prompt"].split("【前文】")[0].replace("【状态表】", ""))
        assert parse_completion(r["completion"]) is not None
        assert r["meta"]["max_evidence_seg_in_prompt"] < r["seg_idx"]
    assert {r["book_id"] for r in train} <= {"b01", "b02"}
