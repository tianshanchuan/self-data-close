"""n11 on-policy DPO：筛题、配对、质检、损失有限（验收页 n11 行）。"""
import json
import os
import sys

from conftest import load_jsonl, run


def rec(pass_, field_ok, fluency, n=100, viol=None):
    return {"pass": pass_, "field_ok": field_ok, "fluency": fluency, "len_tokens": n,
            "violations": json.dumps(viol or [])}


def test_build_pairs_filters_and_caps():
    import n11_dpo as N
    # 通过率 0.5：留；chosen 取 fluency 最高；rejected 取 field_ok=false；每题最多 2 对
    recs = [rec(True, True, 5), rec(True, True, 3), rec(False, False, 2), rec(False, False, 2)]
    rate, pairs = N.build_pairs(recs, 0.1, 0.9, 0.15)
    assert rate == 0.5 and len(pairs) == 2
    assert pairs[0][0]["fluency"] == 5
    assert all(r["field_ok"] is False for _, r in pairs)
    # 全对 / 全错：整道题丢掉
    assert N.build_pairs([rec(True, True, 5)] * 4, 0.1, 0.9, 0.15)[1] == []
    assert N.build_pairs([rec(False, False, 5)] * 4, 0.1, 0.9, 0.15)[1] == []
    # 长度差超过 15%：不成对
    assert N.build_pairs([rec(True, True, 5, 100), rec(False, False, 2, 200)], 0.1, 0.9, 0.15)[1] == []


def test_dpo_loss_finite_and_decreasing():
    import torch
    import n11_dpo as N
    big = N.dpo_loss(torch.tensor(5.0), torch.tensor(0.0), 0.1, 0.1)
    small = N.dpo_loss(torch.tensor(0.0), torch.tensor(0.0), 0.1, 0.1)
    assert torch.isfinite(big) and torch.isfinite(small)
    assert float(big) < float(small), "margin 越大，偏好损失应越小"


def test_n11_end_to_end(pipe, monkeypatch, tmp_path):
    """用 mock 裁判 + 合成的采样结果跑完整条链路（真实模型下 0 对，这里替换采样函数）。"""
    import n10_sft  # noqa: F401  确保 SFT 依赖已就绪
    # 先有一个 SFT run（n11 从它的 config 里取基座名、从 adapter 里取权重）
    run(["n10_sft.py", "--init", "base", "--data-dir", pipe["step"]("07_sft_build"), "--tiny",
         "--run-name", "b1", "--max-train-steps", "1", "--epochs", "1", "--max-len", "256",
         "--accum", "2", "--limit-eval", "1"], env=pipe["env"])

    import n11_dpo as N
    train = load_jsonl(os.path.join(pipe["step"]("07_sft_build"), "train.jsonl"))
    by_prompt = {r["prompt"]: r["completion"] for r in train}

    def make_bad(gold):
        """乱写的状态表，但长度与标准答案接近（长度差超过 15% 就不成对，会掩盖要测的逻辑）。"""
        head, _, table = gold.partition("【新状态表】")
        pad = "无名氏｜位置：某地\n"
        while len(pad) < len(table):
            pad += "无名氏｜位置：某地\n"
        return head + "【新状态表】\n" + pad

    def fake_sample_k(model, tok, prompt, k, temperature, top_p, device, max_new):
        # 用这道题自己的标准答案当 chosen，乱写的当 rejected，保证通过率是 0.5
        gold = by_prompt.get(prompt)
        if gold is None:
            return ["【续写】\n无\n【新状态表】\n无"] * k
        return [gold, gold, make_bad(gold), make_bad(gold)][:k]

    monkeypatch.setattr(N, "sample_k", fake_sample_k)
    out = os.path.join(pipe["root"], "dpo")
    argv = ["n11_dpo.py", "--sft-run", "b1", "--sft-dir", pipe["step"]("10_sft"),
            "--data-dir", pipe["step"]("07_sft_build"), "--k", "4", "--max-prompts", "3",
            "--run-name", "b3", "--judge", "mock", "--max-len", "256", "--accum", "1",
            "--max-steps", "20", "--limit-eval", "1", "--out", out]
    monkeypatch.setattr(sys, "argv", argv)
    N.main()

    d = os.path.join(out, "b3")
    pairs = load_jsonl(os.path.join(d, "pairs.jsonl"))
    assert pairs, "应该有偏好对（合成采样里有一半通过）"
    for p in pairs:
        assert p["chosen"] != p["rejected"]
    qc = json.load(open(os.path.join(d, "pair_qc.json"), encoding="utf-8"))
    assert set(qc) >= {"q_tie", "q_identical", "q_rm_flip", "q_len_only"}
    curve = load_jsonl(os.path.join(d, "train_curve.jsonl"))
    assert curve and all("reward_chosen" in r and "reward_rejected" in r for r in curve)
    assert all(abs(r["loss"]) < 1e6 for r in curve)
    assert os.path.exists(os.path.join(d, "adapter", "adapter_config.json"))
