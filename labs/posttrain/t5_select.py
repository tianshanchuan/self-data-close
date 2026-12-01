"""第 5 步：选数——同样多的条数，用不同策略选出训练集。

五个方案（每个方案都选 --n 条，默认 3000）：
  random     从第 3 步保留的里随机选（基线）
  full       不选，第 3 步保留的全部用上（看"数据越多越好"是不是成立；条数和其它方案不同，单独解读）
  quality    按奖励模型分从高到低取前 n 条
  diverse    每个主题簇按簇大小的平方根分配名额，簇内随机选（只追求多样性）
  qd         质量 × 多样性 × 复杂度：每个主题簇按平方根分配名额，簇内按 0.7·rm_pct + 0.3·complexity 排序取前几名
所有方案都排除：固定评测集的指令（按 prompt_sha1）、第 6 步判为污染的对话（exclude_conv_ids.parquet）。
输出：每个方案一个目录，train.jsonl（训练用）、conv_ids.parquet、card.json（数据卡片，含 conv_ids_sha1 指纹）。

运行：python labs/posttrain/t5_select.py
      python labs/posttrain/t5_select.py --n 2000
"""
import argparse
import hashlib
import json
import os

import numpy as np
import pandas as pd

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=3000)
ap.add_argument("--seed", type=int, default=0)
ap.add_argument("--extra", default="", help="第 8 步补的数据（parquet），追加成新方案 qd_loop")
args = ap.parse_args()
rng = np.random.default_rng(args.seed)

df = E.read("04_scored")
held = set(E.read("01_raw", "heldout.parquet").prompt_sha1)
exc_p = E.path("06_decontam", "exclude_conv_ids.parquet")
exc = set(pd.read_parquet(exc_p).conv_id) if os.path.isfile(exc_p) else set()
if exc:
    print(f"剔除第 6 步判为污染的对话 {len(exc)} 条")
df = df[~df.prompt_sha1.isin(held) & ~df.conv_id.isin(exc)].reset_index(drop=True)  # ~ 取反
print(f"候选 {len(df)} 条 · 主题簇 {df.topic.nunique()} 个")


def quota(n):
    size = df.topic.value_counts()
    w = np.sqrt(size)  # 平方根：大簇多给、但不按比例多给，小簇也能分到名额
    q = (w / w.sum() * n).round().astype(int).clip(upper=size)  # 名额不超过簇本身的大小
    while q.sum() < n:  # 四舍五入后不够 n 条时，从还有余量的簇里补
        room = (size - q)[size > q]
        q[room.idxmax()] += 1
    while q.sum() > n:
        q[q.idxmax()] -= 1
    return q


def by_topic(score):
    q, out = quota(args.n), []
    for t, k in q.items():
        g = df[df.topic == t]
        out.append(g.nlargest(k, score) if score else g.sample(k, random_state=int(t) + args.seed))
    return pd.concat(out)


df["qd_score"] = 0.7 * df.rm_pct + 0.3 * df.complexity
recipes = {
    "random": ("随机选（基线）", df.sample(args.n, random_state=args.seed)),
    "full": ("第 3 步保留的全部", df),
    "quality": ("奖励模型分最高的", df.nlargest(args.n, "rm_score")),
    "diverse": ("按主题均衡、簇内随机", by_topic(None)),
    "qd": ("按主题均衡、簇内质量和复杂度最高", by_topic("qd_score")),
}
if args.extra:
    ext = pd.read_parquet(args.extra)
    base = recipes["qd"][1]
    recipes["qd_loop"] = ("qd + 第 8 步定向补的数据（替换 qd 里分数最低的同等条数）", pd.concat([base.nlargest(len(base) - len(ext), "qd_score"), ext], ignore_index=True))  # 总条数不变，才能和 qd 公平比较

for name, (desc, s) in recipes.items():
    d = os.path.join(E.STEP["05_select"], name)
    os.makedirs(d, exist_ok=True)
    ids = sorted(s.conv_id)
    with open(os.path.join(d, "train.jsonl"), "w", encoding="utf-8") as f:
        for m in s.messages:
            f.write(json.dumps({"messages": E.msgs(m)}, ensure_ascii=False) + "\n")  # 一行一条对话，SFT 训练直接读
    pd.DataFrame({"conv_id": ids}).to_parquet(os.path.join(d, "conv_ids.parquet"), index=False)
    card = {"recipe": name, "description": desc, "convs": len(s), "seed": args.seed,
            "conv_ids_sha1": hashlib.sha1("\n".join(ids).encode()).hexdigest(),  # 数据指纹：第 7 步训练结果靠它对上这一版数据
            "mean_rm": round(float(s.rm_score.mean()), 4), "mean_complexity": round(float(s.complexity.mean()), 4),
            "topics": int(s.topic.nunique()), "source_share": s.source.value_counts(normalize=True).round(4).to_dict(),
            "resp_chars_median": int(s.response.str.len().median())}
    json.dump(card, open(os.path.join(d, "card.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"{name:8s} {len(s):6d} 条 · 奖励分均值 {card['mean_rm']:+.2f} · 复杂度 {card['mean_complexity']:.2f} · 主题 {card['topics']:3d} · 回答中位长度 {card['resp_chars_median']:5d} · {card['source_share']}")
print("\n注意回答长度：奖励模型普遍偏爱长回答，quality 方案的回答会明显变长。第 7 步要单独看长度，防止把'变长'误当成'变好'。")
