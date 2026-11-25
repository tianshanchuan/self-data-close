"""第 3 步：三级去重——精确去重 → URL 去重 → MinHash LSH 近似去重，只在第 2 步保留的文档上做。

MinHash 参数怎么选：
  num_perm = b × r（b 个 band，每个 band r 行）。两篇 Jaccard 相似度为 s 的文档，被判成候选重复的概率
  P(s) = 1 − (1 − s^r)^b，是一条 S 形曲线，拐点约在 (1/b)^(1/r)。
  FineWeb 用 5-gram、112 个哈希 = 14 band × 8 行，拐点 ≈ 0.72。本脚本默认同样设置，并打印曲线供你调参。
去掉谁：同一重复簇只保留一篇（这里保留最早出现的那篇）。
质量检查：抽样候选重复对，计算真实 Jaccard，估计误判率。

运行：python labs/pretrain/p3_dedup.py
      python labs/pretrain/p3_dedup.py --bands 20 --rows 5       （换参数对比去重率）
"""
import argparse
import hashlib
import os
import re

import pandas as pd
from datasketch import MinHash, MinHashLSH  # datasketch：MinHash 签名和 LSH 索引的现成实现

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--ngram", type=int, default=5)  # shingle 长度：连续 5 个词为一个片段
ap.add_argument("--bands", type=int, default=14)  # b：签名分成几段
ap.add_argument("--rows", type=int, default=8)  # r：每段几个哈希值
ap.add_argument("--check-pairs", type=int, default=200, help="抽样多少对候选重复计算真实 Jaccard")
ap.add_argument("--to-iceberg", action="store_true")
args = ap.parse_args()

b, r = args.bands, args.rows  # 多重赋值
print("候选概率曲线 P(s) = 1-(1-s^r)^b：", {s: round(1 - (1 - s ** r) ** b, 3) for s in (0.5, 0.6, 0.7, 0.8, 0.9)},  # 字典推导式：几个相似度下被判为候选的概率；** 是乘方
      f"拐点≈{(1 / b) ** (1 / r):.2f}")

df = E.read_docs("02_filtered")
df = df[df.kept].reset_index(drop=True)  # df[布尔列] 只取为 True 的行：只处理第 2 步保留的文档
norm = lambda t: re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", t.lower())).strip()  # 归一化：小写 → 删标点（[^\w\s] 指"非词字符且非空白"）→ 连续空白合成一个空格

df["norm_sha1"] = [hashlib.sha1(norm(t).encode()).hexdigest() for t in df.text]  # 第 1 级 精确去重：归一化后的指纹
df["dup_exact"] = df.duplicated("norm_sha1", keep="first")  # duplicated：这个值前面出现过就为 True；keep="first" 保留第一次出现的
df["dup_url"] = ~df.dup_exact & df.duplicated("url", keep="first")  # 第 2 级 URL 去重：不是精确重复、但 URL 出现过（同一网页被不同 dump 抓了多次）


def shingles(t, n):
    w = norm(t).split()  # 归一化后按空格切成词
    return {" ".join(w[i:i + n]) for i in range(max(1, len(w) - n + 1))}  # 集合推导式：每 n 个相邻词拼成一个片段，set 自动去掉重复片段


lsh = MinHashLSH(num_perm=b * r, params=(b, r))  # 第 3 级 MinHash LSH 索引；params 指定 (段数, 每段行数)
mh, cluster = {}, {}  # cluster：重复文档的行号 → 它所属簇里最早那篇的行号
for i, (t, gone) in enumerate(zip(df.text, df.dup_exact | df.dup_url)):  # zip 同时遍历正文和"是否已被前两级删掉"；(t, gone) 是元组解包
    if gone:
        continue  # 已被精确或 URL 去重删掉的跳过
    m = MinHash(num_perm=b * r, seed=1)  # 每篇文档一个签名，seed 固定保证可复现
    for s in shingles(t, args.ngram):
        m.update(s.encode("utf-8"))  # 把每个片段喂进签名
    hits = lsh.query(m)  # 查索引：返回已入库、可能和它重复的文档行号
    if hits:
        cluster[i] = min(hits)  # 有候选就归入已有簇，指向簇里最早的那篇
    else:
        lsh.insert(i, m)  # 没有候选，作为新簇的代表放进索引
    mh[i] = m
    if (i + 1) % 20000 == 0:
        print(f"  MinHash {i + 1}/{len(df)}")
df["dup_minhash"] = df.index.isin(cluster.keys())  # isin：行号在 cluster 里就是 MinHash 重复
df["dup_of"] = [cluster.get(i, -1) for i in df.index]  # dict.get(键, 默认值)：不是重复的记为 -1
df["dup_of_doc"] = [df.doc_id[j] if j >= 0 else None for j in df.dup_of]  # 簇代表文档的 doc_id：行号只在内存里有意义，入湖后要靠它在 SQL 里查重复簇
df["kept"] = ~(df.dup_exact | df.dup_url | df.dup_minhash)  # | 是逐行"或"：三级都没命中才保留

n = len(df)
lv = [("精确去重", df.dup_exact), ("URL 去重", df.dup_url), ("MinHash 近似去重", df.dup_minhash)]
for name, s in lv:
    print(f"{name:12s} 去掉 {int(s.sum()):6d} 篇（{s.mean():.2%}）")  # :12s 左对齐占 12 格；:6d 整数占 6 格；:.2% 两位小数的百分比
print(f"去重后保留 {int(df.kept.sum())}/{n} 篇")

pairs = [(i, j) for i, j in cluster.items()][: args.check_pairs]  # 质量检查：取前若干对 (重复文档, 它的代表)
jac = [len(shingles(df.text[i], args.ngram) & shingles(df.text[j], args.ngram)) /
       max(1, len(shingles(df.text[i], args.ngram) | shingles(df.text[j], args.ngram))) for i, j in pairs]  # 真实 Jaccard = 片段交集大小 / 并集大小（& 和 | 是集合运算）
if jac:
    js = pd.Series(jac)
    print(f"抽检 {len(js)} 对：真实 Jaccard 中位数 {js.median():.2f}，< 0.5 的（可能误判）占 {(js < 0.5).mean():.1%}")
    ex = [f"### Jaccard={j:.2f}\nA: {df.text[a][:300]}\n\nB: {df.text[c][:300]}\n" for (a, c), j in zip(pairs[:5], jac[:5])]  # 前 5 对写成样例，便于肉眼对比
    open(os.path.join(E.STEP["03_dedup"], "pairs.md"), "w", encoding="utf-8").write("# 近似重复样例\n\n" + "\n".join(ex))
E.write_docs(df, "03_dedup")
if args.to_iceberg:
    E.stats_to_iceberg(df, "pretrain.docs_dedup")
