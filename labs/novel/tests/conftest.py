"""pytest 公共夹具：生成测试书 → 跑 n1~n7 → 所有用例共享这份产物。

约定（验收页第五节）：测试书一律用 NOVEL_TOKENIZER=char 与测试参数，
不用正式默认值（12 章的书放不下 2/2/1 的留出块）。
"""
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(HERE)
PY = sys.executable

# n_env 在 import 时就读取这些变量，所以必须在任何 lab 模块被 import 之前设置
os.environ["NOVEL_TOKENIZER"] = "char"
os.environ.setdefault("NOVEL_OUT", os.path.join("/tmp", "novel_test_out"))


def run(args, expect=0, env=None):
    """跑一个 lab 脚本，返回 CompletedProcess。expect=None 表示不检查退出码。"""
    e = dict(os.environ)
    if env:
        e.update(env)
    p = subprocess.run([PY] + args, cwd=LAB, capture_output=True, text=True, env=e)
    if expect is not None:
        assert p.returncode == expect, f"退出码 {p.returncode} != {expect}\nSTDOUT:\n{p.stdout[-3000:]}\nSTDERR:\n{p.stderr[-3000:]}"
    return p


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory):
    """生成测试书（确定性，同 seed 同输出）。"""
    out = tmp_path_factory.mktemp("fixtures")
    p = subprocess.run([PY, os.path.join(LAB, "spec", "make_fixture.py"), "--out", str(out),
                        "--seed", "7", "--chapters", "12"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr[-3000:]
    return str(out)


@pytest.fixture(scope="session")
def out_dir(tmp_path_factory):
    return str(tmp_path_factory.mktemp("nout"))


@pytest.fixture(scope="session")
def pipe(fixtures, out_dir):
    """跑 n0~n7，返回各步目录。"""
    env = {"NOVEL_OUT": out_dir, "NOVEL_TOKENIZER": "char"}
    books = os.path.join(fixtures, "books.csv")
    S = lambda k: os.path.join(out_dir, k)  # noqa: E731
    run(["n0_check.py", "--books-csv", books, "--probe-n", "6", "--probe-model", "mock", "--no-model"], env=env)
    run(["n1_ingest.py", "--books-csv", books], env=env)
    run(["n2_holdout.py", "--chapters", os.path.join(S("01_raw"), "chapters.parquet"), "--books-csv", books,
         "--val-blocks", "1", "--block-chapters", "1", "--buffer", "1"], env=env)
    run(["n3_dedup.py", "--chapters", os.path.join(S("01_raw"), "chapters.parquet"),
         "--manifest", os.path.join(S("02_holdout"), "split_manifest.json"), "--books-csv", books,
         "--ngram", "5", "--num-perm", "128", "--sim", "0.8", "--book-sim", "0.5"], env=env)
    run(["n4_filter.py", "--chapters", os.path.join(S("03_dedup"), "chapters.parquet"),
         "--min-cjk", "0.6", "--min-chars", "50"], env=env)
    run(["n5_ledger.py", "--chapters", os.path.join(S("04_filtered"), "chapters.parquet"),
         "--manifest", os.path.join(S("02_holdout"), "split_manifest.json"),
         "--extractor-a", f"mock:{os.path.join(fixtures, 'expected')}",
         "--extractor-b", f"mock:{os.path.join(fixtures, 'expected')}",
         "--seg-max-tokens", "120", "--seg-soft-tokens", "60", "--seg-min-tokens", "20"], env=env)
    run(["n6_cpt_mix.py", "--chapters", os.path.join(S("04_filtered"), "chapters.parquet"),
         "--manifest", os.path.join(S("02_holdout"), "split_manifest.json"), "--recipe", "series",
         "--replay-file", os.path.join(fixtures, "replay", "replay.txt"), "--replay-ratio", "0.2",
         "--ctx", "64", "--epochs", "3"], env=env)
    run(["n7_sft_build.py", "--ledger-dir", S("05_ledger"),
         "--chapters", os.path.join(S("04_filtered"), "chapters.parquet"),
         "--manifest", os.path.join(S("02_holdout"), "split_manifest.json"),
         "--n-samples", "600", "--window-tokens", "400", "--near-max", "100", "--mid-max", "250",
         "--trap-per-cell", "1", "--action-model", "mock", "--trap-model", "mock"], env=env)
    # n5 的人工抽查结果：mock 抽取器用标准答案，精度按 1.0 记（真实书必须人工填）
    with open(os.path.join(S("05_ledger"), "audit_result.json"), "w", encoding="utf-8") as f:
        json.dump({"checked": 100, "total_facts": 282, "correct_facts": 282, "precision": 1.0}, f)
    return {"root": out_dir, "fixtures": fixtures, "env": env, "step": S}


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]
