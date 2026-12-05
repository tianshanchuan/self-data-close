"""n2 追加断言：跑两次 split_manifest 的 sha256 相同（验收页 n2 行最后一条）。"""
import json
import os

from conftest import run


def test_n2_rerun_sha256_stable(pipe, fixtures):
    chapters = os.path.join(pipe["step"]("01_raw"), "chapters.parquet")
    books = os.path.join(fixtures, "books.csv")
    args = ["n2_holdout.py", "--chapters", chapters, "--books-csv", books,
            "--val-blocks", "1", "--block-chapters", "1", "--buffer", "1"]
    mans = []
    for name in ("holdout_a", "holdout_b"):
        d = os.path.join(pipe["root"], name)
        run(args, env={"NOVEL_OUT": d, "NOVEL_TOKENIZER": "char"})
        mans.append(json.load(open(os.path.join(d, "02_holdout", "split_manifest.json"), encoding="utf-8")))

    main = json.load(open(os.path.join(pipe["step"]("02_holdout"), "split_manifest.json"), encoding="utf-8"))
    assert mans[0]["sha256"] == mans[1]["sha256"] == main["sha256"], "sha256 不含 created_at，重跑必须相同"
    assert mans[0]["chapters"] == mans[1]["chapters"] == main["chapters"]
    assert mans[0]["books"] == main["books"]
