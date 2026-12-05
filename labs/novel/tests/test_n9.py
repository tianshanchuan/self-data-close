"""n9 持续预训练：冒烟档验收（验收页 n9 行）。"""
import json
import math
import os

import numpy as np

from conftest import load_jsonl, run


def test_n9_tiny_smoke(pipe):
    mix = os.path.join(pipe["step"]("06_cpt_mix"), "series")
    run(["n9_cpt_train.py", "--mix-dir", mix, "--tiny", "--max-steps", "30", "--run-name", "tiny",
         "--global-batch-seqs", "4", "--eval-frac", "0.3"], env=pipe["env"])
    d = os.path.join(pipe["step"]("09_cpt"), "tiny")
    curve = load_jsonl(os.path.join(d, "train_curve.jsonl"))
    evals = [r for r in curve if r["val_novel_loss"] is not None]
    assert evals, "至少要有 1 行带 val_novel_loss"
    # 第 0 步的 loss 应在 ln(词表大小) 附近（验收页：误差 0.3 以内）
    ln_vocab = math.log(135600)
    assert abs(evals[0]["val_novel_loss"] - ln_vocab) < 0.3, (evals[0]["val_novel_loss"], ln_vocab)
    # 30 步后 loss 下降
    train = [r["train_loss"] for r in curve if r["train_loss"] is not None]
    assert len(train) >= 2 and train[-1] < train[0], train[:3] + train[-3:]
    # config 里的 mix manifest sha256 与实际一致
    cfg = json.load(open(os.path.join(d, "config.json"), encoding="utf-8"))
    import n_env as E
    assert cfg["mix_manifest_sha256"] == E.sha256_file(os.path.join(mix, "manifest.json"))
    # best/ 能被 from_pretrained 重新加载
    from transformers import AutoModelForCausalLM
    m = AutoModelForCausalLM.from_pretrained(os.path.join(d, "best"))
    assert m is not None


def test_n9_leak_rate_low(pipe):
    """真实批次上 x[t]==y[t] 的比例必须低于 0.2（否则标签没移位）。"""
    import n_common as C
    mix = os.path.join(pipe["step"]("06_cpt_mix"), "series")
    man = json.load(open(os.path.join(mix, "manifest.json"), encoding="utf-8"))
    ctx = man["ctx"]
    arr = np.fromfile(os.path.join(mix, "train_e0.bin"), dtype=np.uint32)[:ctx * 4].reshape(4, ctx)
    x = arr[:, :-1].reshape(-1).tolist()
    y = arr[:, 1:].reshape(-1).tolist()
    assert C.leak_rate(x, y) < 0.2
    # 反过来：不移位（y 用同一位置）时泄漏率应该很高，证明这个检查有效
    assert C.leak_rate(x, x) == 1.0
