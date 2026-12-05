"""n7 追加断言：noop / no_state 比例、陷阱事实可查、距离分档一致、cell_counts（验收页 n7 行）。"""
import json
import os

import pandas as pd

from conftest import load_jsonl

NEAR_MAX, MID_MAX = 100, 250          # 测试书参数（验收页第五节 n7 行）


def _samples(pipe):
    d = pipe["step"]("07_sft_build")
    out = {}
    for name in ("train", "dev", "test_trap", "test_natural", "ood_trap"):
        out[name] = load_jsonl(os.path.join(d, f"{name}.jsonl"))
    return out


def test_n7_noop_and_nostate_ratios(pipe):
    train = _samples(pipe)["train"]
    assert len(train) >= 20, "样本太少，比例断言没有意义"
    noop = sum(1 for r in train if r["kind"] == "noop") / len(train)
    nostate = sum(1 for r in train if r["mode"] == "no_state") / len(train)
    assert abs(noop - 0.15) <= 0.10, f"noop 比例 {noop:.2%} 偏离 15% 超过 10 个点"
    assert abs(nostate - 0.20) <= 0.10, f"no_state 比例 {nostate:.2%} 偏离 20% 超过 10 个点"


def test_n7_trap_fact_ids_resolvable_and_band_consistent(pipe):
    led = pd.read_parquet(os.path.join(pipe["step"]("05_ledger"), "ledger.parquet"))
    ids = set(led.fact_id)
    s = _samples(pipe)
    traps = [r for k in ("test_trap", "dev", "ood_trap") for r in s[k] if r["kind"] == "trap"]
    assert traps, "没有生成任何陷阱题"
    for r in traps:
        t = r["meta"]["trap"]
        assert t["fact_id"] in ids, f"{r['sample_id']} 的 fact_id 在账本里查不到"
        d = int(t["distance_tokens"])
        want = "近" if d <= NEAR_MAX else ("中" if d <= MID_MAX else "远")
        assert r["meta"]["cell"]["dist"] == want, f"{r['sample_id']} 距离 {d} 应属「{want}」档"
        # cell.type 用的是状态表里的列名（伤势生死 → 伤势），与 trap.expected.field 一致
        assert r["meta"]["cell"]["type"] == t["expected"]["field"]
        assert r["meta"]["cell"]["type"] in ("位置", "伤势", "持有", "关系")
        assert t["expected"]["entity"] and t["expected"]["must_equal"]


def test_n7_cell_counts_match_samples(pipe):
    d = pipe["step"]("07_sft_build")
    cc = json.load(open(os.path.join(d, "cell_counts.json"), encoding="utf-8"))
    s = _samples(pipe)
    actual = {}
    for split in ("dev", "test_trap", "ood_trap"):
        for r in s[split]:
            if r["kind"] != "trap":
                continue
            typ, dist = r["meta"]["cell"]["type"], r["meta"]["cell"]["dist"]
            actual.setdefault(split, {}).setdefault(typ, {}).setdefault(dist, 0)
            actual[split][typ][dist] += 1
    for split, by_type in actual.items():
        for typ, by_dist in by_type.items():
            for dist, n in by_dist.items():
                assert cc[split][typ][dist] == n, f"{split}/{typ}/{dist} 计数不符"
    # 不足一题的格子也必须列在 cell_counts 里（0 值），不能悄悄缺失
    for split, by_type in cc.items():
        for typ, by_dist in by_type.items():
            assert set(by_dist) == {"近", "中", "远"}, f"{split}/{typ} 缺档位"
