"""n10 SFT：标签对齐、泄漏检查、dev 早停、不碰测试集（验收页 n10 行）。"""
import json
import os

import pandas as pd

from conftest import load_jsonl, run


def sft_run(pipe, name="b1"):
    run(["n10_sft.py", "--init", "base", "--data-dir", pipe["step"]("07_sft_build"), "--tiny",
         "--run-name", name, "--max-train-steps", "2", "--epochs", "1", "--max-len", "256",
         "--accum", "2", "--limit-eval", "2"], env=pipe["env"])
    return os.path.join(pipe["step"]("10_sft"), name)


def test_n10_labels_mask_prompt(pipe):
    """prompt 部分标签全为 -100；未移位的写法泄漏率 1.0，正确移位 0.0。"""
    import n_common as C
    import n10_sft as N
    import n_env as E
    row = load_jsonl(os.path.join(pipe["step"]("07_sft_build"), "train.jsonl"))[0]
    ids, labels = N.encode_example(row, E.get_tokenizer(), 4096)
    n_prompt = len(E.get_tokenizer().encode(row["prompt"], add_special_tokens=False))
    assert all(v == -100 for v in labels[:n_prompt])
    assert all(v != -100 for v in labels[n_prompt:])
    assert C.leak_rate(ids[:-1], labels[1:]) < 0.2          # 正确移位
    assert C.leak_rate(ids[:-1], ids[:-1]) == 1.0            # 未移位


def test_n10_trains_and_writes_generations(pipe):
    d = sft_run(pipe)
    cfg = json.load(open(os.path.join(d, "config.json"), encoding="utf-8"))
    assert cfg["group"] == "B1" and cfg["init"] == "base"
    g = pd.read_parquet(os.path.join(d, "generations.parquet"))
    for col in ("sample_id", "group", "split", "mode", "cell_type", "cell_dist", "output", "parsed_ok",
                "narrative", "table_json", "field_correct", "verdict", "over_edit"):
        assert col in g.columns, col
    assert set(g.split) == {"dev"}, "不带 --final 时不能碰测试集"
    # 200 步内字段准确率不应超过 0.99（超过视为标签泄漏）
    assert g.field_correct.astype(float).mean() <= 0.99
    assert os.path.exists(os.path.join(d, "adapter", "adapter_config.json"))
    curve = load_jsonl(os.path.join(d, "train_curve.jsonl"))
    assert any(r.get("dev_field_acc") is not None for r in curve)


def test_n10_b0_needs_no_training(pipe):
    run(["n10_sft.py", "--b0", "--data-dir", pipe["step"]("07_sft_build"), "--tiny", "--run-name", "b0",
         "--max-len", "256", "--limit-eval", "1"], env=pipe["env"])
    d = os.path.join(pipe["step"]("10_sft"), "b0")
    cfg = json.load(open(os.path.join(d, "config.json"), encoding="utf-8"))
    assert cfg["group"] == "B0" and cfg["prompt"] == "P10"
    assert len(cfg["examples"]) <= 3
    g = pd.read_parquet(os.path.join(d, "generations.parquet"))
    assert set(g.group) == {"B0"} and set(g.split) == {"dev"}
