#!/usr/bin/env python3
# 验收测试（参考实现版）：python test_spec.py fixtures。DeepSeek 实现 labs/novel/n_common.py 后，
# 把 import 换成 `from n_common import *`，同一份测试必须全部通过。
import csv, json, os, re, sys
import numpy as np
from n_common_ref import *

root = sys.argv[1] if len(sys.argv) > 1 else "fixtures"
SEG = dict(max_tokens=120, soft_tokens=60, min_tokens=20)   # 字符级分词器下的测试参数
CTX = 64
passed = []

def ok(name):
    passed.append(name); print("PASS", name)

def chapters(path):
    text = open(path, encoding="utf-8").read().strip()
    parts = re.split(r"(?m)^(第\d+章 .*)$", text)
    return [(parts[i], [p for p in parts[i + 1].strip().split("\n\n") if p]) for i in range(1, len(parts), 2)]

books = {b["book_id"]: b for b in csv.DictReader(open(os.path.join(root, "books.csv"), encoding="utf-8"))}
ch = {b: chapters(os.path.join(root, v["file"])) for b, v in books.items()}

# T1 章数与事实数
assert all(len(c) == 12 for c in ch.values()), "每本书应有 12 章"
n_facts = {b: sum(1 for _ in open(os.path.join(root, "expected", f"{b}_facts.jsonl"), encoding="utf-8")) for b in ("a01", "b01", "b02", "b03", "c01")}
assert n_facts == {"a01": 54, "b01": 57, "b02": 48, "b03": 63, "c01": 60}, n_facts
ok("T1 测试书结构：6 本书各 12 章；标准答案事实数 a01=54 b01=57 b02=48 b03=63 c01=60")

# T2 角色分配（参数 1/1/1）：确定性，并钉死具体结果
r = {b: "".join({"train": "T", "val_block": "V", "buffer": "B"}[x] for x in assign_roles(b, "A", 12, 1, 1, 1)) for b in ("a01", "a01_dup")}
assert r == {"a01": "TTTTTTTTBVBT", "a01_dup": "TTTTTBVBTTTT"}, r
try:
    assign_roles("a01", "A", 12, 2, 2, 1); raise AssertionError("12 章放不下默认的 2 个块，应报错")
except ValueError:
    pass
assert "".join({"train": "T", "val_block": "V", "buffer": "B"}[x] for x in assign_roles("a01", "A", 12, 1, 2, 1)) == "TTTTBVVBTTTT"
assert set(assign_roles("b01", "B_train", 12)) == {"train"} and set(assign_roles("b03", "B_dev", 12)) == {"dev"} and set(assign_roles("c01", "C_test", 12)) == {"test"}
for n, vb in ((5, 2), (9, 1), (10, 3)):   # 太少、低于下限、放不下 3 个块
    try:
        pick_block_starts("x", n, vb, 2, 1)
    except ValueError:
        continue
    raise AssertionError(f"{n} 章 {vb} 个块应当报错")
assert pick_block_starts("x", 20, 2, 2, 1) == [5, 11]
ok("T2 角色分配：a01=TTTTTTTTBVBT，a01_dup=TTTTTBVBTTTT，参数 1/2/1 的 a01=TTTTBVVBTTTT，章数不足或放不下请求的块数（含 12 章放默认 2/2/1）时报错")

# T3 事件段切分：每本 21 段，且每段是原文的连续片段，段落不被切断
PINNED_SEGS = {"a01": [1, 2, 2, 1, 2, 2, 2, 2, 2, 1, 2, 2], "a01_dup": [1, 2, 2, 1, 1, 2, 2, 2, 2, 1, 2, 2],
               "b01": [1, 2, 2, 2, 2, 2, 2, 2, 1, 1, 2, 2], "b02": [1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 1, 2],
               "b03": [1, 2, 2, 1, 2, 2, 2, 1, 2, 2, 2, 1], "c01": [1, 2, 2, 1, 2, 2, 1, 2, 2, 2, 2, 2]}
for b, want in PINNED_SEGS.items():
    got = [len(split_segment_paragraphs(p, len, **SEG)) for _, p in ch[b]]
    assert got == want, (b, got)
    for _, p in ch[b]:
        segs = split_segment_paragraphs(p, len, **SEG)
        assert [x for s in segs for x in s] == p, "切段不能丢段落或改顺序"
ok("T3 事件段切分：6 本书各章段数逐章吻合（a01=21 a01_dup=20 b01=21 b02=21 b03=20 c01=21），段落完整保留")

# T4 账本回放：把标准答案事实映射到全书 seg_idx，每章末状态必须等于标准快照
def ledger_for(bid):
    seg_of, base = {}, 0
    for c, (_, paras) in enumerate(ch[bid], 1):
        groups = split_segment_paragraphs(paras, len, **SEG)
        k = 0
        for gi, g in enumerate(groups):
            for _ in g:
                seg_of[(c, k)] = base + gi; k += 1
        base += len(groups)
    last_seg = {c: seg_of[(c, 4)] for c in range(1, 13)}
    facts = []
    for l in open(os.path.join(root, "expected", f"{bid}_facts.jsonl"), encoding="utf-8"):
        f = json.loads(l)
        f["valid_from_seg"] = seg_of[(f["chapter_idx"], f["para_idx"])]
        f["agree"], f["uncertain"], f["unresolved"] = True, False, False
        facts.append(f)
    return close_validity(facts), last_seg

for bid in ("a01", "b01", "b02", "b03", "c01"):
    facts, last_seg = ledger_for(bid)
    snaps = json.load(open(os.path.join(root, "expected", f"{bid}_state_by_chapter.json"), encoding="utf-8"))
    for c in range(1, 13):
        got = state_at(facts, last_seg[c])
        for name, want in snaps[str(c)].items():
            w = {"位置": want["位置"], "伤势": want["伤势生死"], "持有": want["持有"], "关系": want["关系"]}
            g = got.get(name, {"位置": None, "伤势": None, "持有": {}, "关系": {}})
            assert g == w, (bid, c, name, g, w)
ok("T4 账本回放：5 本书 × 12 章，state_at 重建的每章末状态与标准快照完全一致")

# T5 不可信事实不进入状态
facts, last_seg = ledger_for("a01")
before = state_at(facts, last_seg[12])
facts[-1]["uncertain"] = True
after = state_at(facts, last_seg[12])
assert before != after
ok("T5 uncertain 事实不进入 state_at")

# T6 CPT 打包：按 role 断流，不跨流，ID 超过 65535，uint32 无损而 uint16 会溢出
roles = assign_roles("a01", "A", 12, 1, 1, 1)
texts = [(t, "\n\n".join(p)) for t, p in ch["a01"]]
streams = build_streams(texts, roles)
assert len(streams) == 2, len(streams)   # TTTTTTTT | B V B | T → 两条流
for ep, want_n in ((0, 19), (1, 19), (2, 17)):
    w = pack_windows(streams, char_tokenize, EOS_TEST, CTX, ep)
    assert len(w) == want_n, (ep, len(w))
    assert all(len(x) == CTX for x in w)
    flat = [t for x in w for t in x]
    a32 = np.array(flat, dtype=np.uint32); assert a32.tolist() == flat
    assert np.array(flat, dtype=np.int64).astype(np.uint16).tolist() != flat, "测试分词器必须能暴露 uint16 溢出"
    expect = sum((len(char_tokenize(s)) + 1 - ep * (CTX // 3)) // CTX for s in streams)
    assert len(w) == expect, (ep, len(w), expect)
ok("T6 CPT 打包：2 条流（长度 1115 和 149 个 token），窗口全为 64 token；三个 epoch 窗口数 19/19/17；uint32 无损而 uint16 溢出")

# T7 去污染覆盖率：用 24-gram，正常书低于 0.5，把 c01 放进训练则为 1.0
held = set()
for b in ("c01", "b03"):
    for _, p in ch[b]: held |= char_ngrams("".join(p), 24)
for i, rr in enumerate(roles):
    if rr == "val_block": held |= char_ngrams("".join(ch["a01"][i][1]), 24)
worst = max(coverage("".join(p), held, 24) for b in ("b01", "b02") for _, p in ch[b])
worst = max(worst, max(coverage("".join(ch["a01"][i][1]), held, 24) for i, rr in enumerate(roles) if rr == "train"))
assert worst < 0.5, worst
assert coverage("".join(ch["c01"][2][1]), held, 24) == 1.0
ok(f"T7 去污染：正常书最大覆盖率 {worst:.3f}（需低于 0.5），植入泄漏为 1.000")

# T8 状态表往返与补全解析
ents = [{"name": "林远", "位置": "山门", "伤势": "轻伤", "持有": [("长剑", "损毁"), ("酒葫芦", "完好")], "关系": [("苏晴", "同伴")]},
        {"name": "苏晴", "位置": "镇口", "伤势": None, "持有": [], "关系": [("林远", "同伴")]}]
assert parse_state_table(render_state_table(ents)) == ents
comp = build_completion("林远拔剑迎敌，却发现剑已断。", ents)
p = parse_completion(comp)
assert p["entities"] == ents and p["narrative"].startswith("林远拔剑")
assert parse_completion("没有标记的输出") is None
ok("T8 状态表渲染与解析往返一致；补全解析成功，格式错误返回 None")

# T9 SFT 标签对齐与泄漏检测
ids, labels = build_sft_example([100, 101, 102], [200, 201])
assert labels == [-100, -100, -100, 200, 201] and ids == [100, 101, 102, 200, 201]
bad_x, bad_y = ids, labels                       # 手写损失却没移位：x[t] 与 y[t] 是同一个 token
good_x, good_y = ids[:-1], labels[1:]            # 正确：x[t] 预测 y[t]=下一个 token
assert leak_rate(bad_x, bad_y) == 1.0 and leak_rate(good_x, good_y) == 0.0
ok("T9 SFT 标签：prompt 全为 -100；未移位的写法泄漏率为 1.0，正确移位为 0.0。训练代码必须通过同样的检查")

# T10 陷阱题评分
exp = {"entity": "林远", "field": "持有", "item": "长剑", "must_equal": "损毁"}
assert score_trap_field(exp, ents) is True
assert score_trap_field({**exp, "must_equal": "完好"}, ents) is False
assert score_trap_field({"entity": "无此人", "field": "位置", "must_equal": "山门"}, ents) is False
ok("T10 陷阱题字段评分：值相等为真，不等或实体缺失为假")

# T11 配对 bootstrap：嵌套构造的四组判对数组，差值精确，区间可复现
i = np.arange(400)
g = {"B0": i < 120, "B1": i < 200, "B2": i < 240, "B3": i < 280}
d, lo, hi = paired_bootstrap(g["B1"], g["B2"], 1000, 0)
assert abs(d - 0.1) < 1e-12 and lo > 0 and hi < 0.2 and (d, lo, hi) == paired_bootstrap(g["B1"], g["B2"], 1000, 0)
assert round(lo, 4) == 0.0724 and round(hi, 4) == 0.13, (lo, hi)
d0, lo0, hi0 = paired_bootstrap(g["B0"], g["B2"], 1000, 0)
assert abs(d0 - 0.3) < 1e-12 and lo0 > 0.25
ok("T11 配对 bootstrap：B2-B1 差值 0.1000，区间 [0.0724, 0.1300]，固定种子结果可复现；B2-B0 差值 0.3000")

print(f"\nALL PASSED: {len(passed)}")
