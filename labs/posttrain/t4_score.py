"""第 4 步：给每条对话打三类信号——质量、主题、复杂度。

  rm_score     奖励模型分：奖励模型读"指令 + 回答"，输出一个分数，越高表示回答越好（越有帮助、越切题）
  topic        主题簇：指令的句向量做 KMeans 聚类，得到 --k 个主题，第 5 步按主题保证多样性
  complexity   指令复杂度：用可解释的规则代替打分模型（约束词个数、指令长度、是否多轮），0–1
  rm_pct       rm_score 在全体里的分位数，第 5 步按它选"质量最高的"

为什么要三类信号：只按质量选，容易选出一堆同类的简单问题（比如都是写作题）；只按多样性选，会混进差的回答。
LIMA、Deita 等工作的结论都是"质量 × 多样性 × 复杂度"一起考虑。

运行：python labs/posttrain/t4_score.py
      python labs/posttrain/t4_score.py --batch 16 --fp16      （MPS 上更快）
"""
import argparse
import re
import time

import numpy as np
import pandas as pd
import torch
from sklearn.cluster import KMeans
from transformers import AutoModelForSequenceClassification, AutoTokenizer

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--k", type=int, default=40, help="主题簇个数")
ap.add_argument("--batch", type=int, default=16)
ap.add_argument("--max-len", type=int, default=512, help="奖励模型最多读多少 token")
ap.add_argument("--fp16", action="store_true")
args = ap.parse_args()
dev = E.device()
src = E.read("03_dedup")
df = src[src.kept].reset_index(drop=True)
t0 = time.time()

tok = AutoTokenizer.from_pretrained(E.RM_SELECT)
rm = AutoModelForSequenceClassification.from_pretrained(E.RM_SELECT, torch_dtype=torch.float16 if args.fp16 else torch.float32).to(dev).eval()  # eval()：关掉 dropout，推理模式
order = np.argsort(df.prompt.str.len() + df.response.str.len())  # 按长度排序再分批：同一批长度接近，补齐浪费少
scores = np.zeros(len(df), dtype=np.float32)
with torch.no_grad():  # 推理不需要梯度，省内存
    for s in range(0, len(df), args.batch):
        ix = order[s:s + args.batch]
        enc = tok(list(df.prompt.iloc[ix]), list(df.response.iloc[ix]), truncation=True, max_length=args.max_len, padding=True, return_tensors="pt").to(dev)  # 两段文本成对编码：指令在前、回答在后
        scores[ix] = rm(**enc).logits[:, 0].float().cpu().numpy()  # 输出只有一维，就是分数
        if (s // args.batch) % 100 == 0:
            print(f"  奖励模型 {s}/{len(df)} · {time.time() - t0:.0f}s", flush=True)
df["rm_score"] = scores.round(4)
df["rm_pct"] = df.rm_score.rank(pct=True).round(4)  # pct=True：返回 0–1 的分位数

from sentence_transformers import SentenceTransformer

emb = SentenceTransformer(E.EMB_MODEL, device=dev).encode(list(df.prompt), batch_size=128, normalize_embeddings=True, show_progress_bar=True)  # 归一化后，点积就是余弦相似度
km = KMeans(n_clusters=args.k, n_init=3, random_state=0).fit(emb)
df["topic"] = km.labels_.astype(int)
np.save(E.path("04_scored", "emb.npy"), emb.astype(np.float16))  # 句向量存下来，第 5 步多样性选数、第 8 步找相似样本都要用

CONSTRAINT = re.compile(r"\b(?:at least|at most|exactly|no more than|must|should|without|only|in \d+ words|bullet|json|table|format|step[- ]by[- ]step|first|then|finally|compare|explain why)\b", re.I)


def complexity(p, turns):
    c = len(CONSTRAINT.findall(p))  # 约束词个数：越多说明指令要求越具体
    return min(1.0, 0.15 * c + min(len(p.split()), 200) / 400 + (0.2 if turns > 2 else 0))  # 三项相加再截到 1；系数是经验值


df["complexity"] = [round(complexity(p, t), 3) for p, t in zip(df.prompt, df.n_turns)]
names = {}
for t in range(args.k):
    words = pd.Series(" ".join(df.prompt[df.topic == t].head(300)).lower().split())  # 这个簇前 300 条指令的所有词
    names[t] = " / ".join(words[words.str.len() > 4].value_counts().head(4).index)  # 出现最多的 4 个长词当作簇名
df["topic_name"] = df.topic.map(names)

print(f"打分 {len(df)} 条 · 耗时 {time.time() - t0:.0f}s")
print("各来源奖励分中位数：", df.groupby("source").rm_score.median().round(2).to_dict())
print("复杂度中位数：", df.groupby("source").complexity.median().round(2).to_dict())
summ = df.groupby(["topic", "topic_name"]).agg(n=("conv_id", "size"), rm=("rm_score", "median"), cx=("complexity", "median")).reset_index().sort_values("n", ascending=False)
summ.to_csv(E.path("04_scored", "topics.csv"), index=False)
print(summ.head(10).to_string(index=False))
lo, hi = df.nsmallest(5, "rm_score"), df.nlargest(5, "rm_score")
rv = ["# 奖励模型分抽检：最低 5 条和最高 5 条，看分数和你的直觉是否一致\n"]
for tag, s in (("最低", lo), ("最高", hi)):
    for _, r in s.iterrows():
        rv.append(f"\n## {tag} · {r.rm_score:.2f} · {r.source}\n\n```\n用户：{r.prompt[:300]}\n助手：{r.response[:400]}\n```\n")
open(E.path("04_scored", "review.md"), "w", encoding="utf-8").write("".join(rv))
E.write(df.drop(columns=[]), "04_scored")
