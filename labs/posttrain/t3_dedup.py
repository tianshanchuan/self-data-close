"""第 3 步：指令去重——保证"问题的多样性"。

后训练数据去重看的是指令（prompt），不是回答：同一个问题出现很多次，模型会在这类问题上学得过多，
而且 alpaca 这类合成数据里有大量模板化的指令（"Generate a list of ..."、"Rewrite the sentence ..."）。
两级，互斥（一条对话只记第一个命中的级别，和预训练第 3 步的约定一样）：
  dup_exact  归一化后指令完全相同
  dup_near   MinHash 近似重复（词 3-gram 的 Jaccard ≥ --threshold）；太短的指令（< --min-words 个词）只做精确去重
簇代表是簇里最早出现的那条；dup_of_conv 记录代表的 conv_id。

运行：python labs/posttrain/t3_dedup.py
      python labs/posttrain/t3_dedup.py --threshold 0.6     （更激进）
"""
import argparse

import pandas as pd
from datasketch import MinHash, MinHashLSH

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--threshold", type=float, default=0.7, help="近似重复的 Jaccard 阈值")
ap.add_argument("--ngram", type=int, default=3)
ap.add_argument("--min-words", type=int, default=8)
ap.add_argument("--perm", type=int, default=128)
args = ap.parse_args()

src = E.read("02_filtered")
df = src[src.kept].reset_index(drop=True)  # 只处理第 2 步保留的
df["dup_exact"] = df.duplicated("prompt_sha1", keep="first")  # 同一指令指纹前面出现过
lsh = MinHashLSH(threshold=args.threshold, num_perm=args.perm)  # LSH：只和"可能相似"的候选比较，不用两两全比
rep = {}  # 重复对话行号 → 簇代表行号
for i, (p, gone) in enumerate(zip(df.prompt, df.dup_exact)):
    w = E.norm(p).split()
    if gone or len(w) < args.min_words:
        continue  # 已是精确重复，或指令太短，跳过
    m = MinHash(num_perm=args.perm, seed=1)
    for g in E.grams(w, args.ngram):
        m.update(g.encode("utf-8"))
    hits = lsh.query(m)
    if hits:
        rep[i] = min(hits)  # 归入已有簇，指向最早那条
    else:
        lsh.insert(i, m)  # 新簇代表
df["dup_near"] = df.index.isin(rep.keys())
df["dup_of_conv"] = [df.conv_id[rep[i]] if i in rep else None for i in df.index]
first = df.drop_duplicates("prompt_sha1").set_index("prompt_sha1").conv_id  # 每个指纹第一次出现的 conv_id
df.loc[df.dup_exact, "dup_of_conv"] = df.loc[df.dup_exact, "prompt_sha1"].map(first)  # 精确重复也记录代表；map 按指纹查表
df["kept"] = ~(df.dup_exact | df.dup_near)
size = df.dup_of_conv.value_counts()  # 每个代表被多少条重复指向
df["cluster_size"] = df.conv_id.map(size).fillna(0).astype(int) + 1  # 代表自己的簇大小（含自己）；非代表记 1

print(f"输入 {len(df)} 条 · 精确重复 {int(df.dup_exact.sum())} · 近似重复 {int(df.dup_near.sum())} · 保留 {int(df.kept.sum())}（{df.kept.mean():.1%}）")
print("各来源去重率：", (1 - df.groupby("source").kept.mean()).round(3).to_dict())
top = df[df.kept].nlargest(10, "cluster_size")  # 最大的 10 个簇：通常是模板化指令
lines = ["# 最大的重复簇（模板化指令）\n"]
for _, r in top.iterrows():
    mem = df[df.dup_of_conv == r.conv_id].prompt.head(3).tolist()  # 簇里的 3 个成员
    lines.append(f"\n## {r.conv_id} · 簇大小 {r.cluster_size}\n\n代表：{r.prompt[:200]}\n\n" + "".join(f"- {x[:200]}\n" for x in mem))
pairs = list(rep.items())[:200]
jac = [len(E.grams(E.norm(df.prompt[a]).split(), args.ngram) & E.grams(E.norm(df.prompt[b]).split(), args.ngram)) /
       max(1, len(E.grams(E.norm(df.prompt[a]).split(), args.ngram) | E.grams(E.norm(df.prompt[b]).split(), args.ngram))) for a, b in pairs]  # 真实 Jaccard，检查 LSH 误判
if jac:
    js = pd.Series(jac)
    print(f"抽检 {len(js)} 对近似重复：真实 Jaccard 中位数 {js.median():.2f}，低于阈值的（误判）占 {(js < args.threshold).mean():.1%}")
open(E.path("03_dedup", "clusters.md"), "w", encoding="utf-8").write("".join(lines))
E.write(df, "03_dedup")
