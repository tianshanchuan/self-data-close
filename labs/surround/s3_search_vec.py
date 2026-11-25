"""阶段 3.4：FAISS 向量检索——以图搜图、用文字搜场景。

索引：IndexFlatIP（精确内积，向量已归一化，所以就是余弦相似度）。数据量到百万级时换 IVF / HNSW 近似索引。
输出：检索结果拼图 out/search_*.jpg，方便人工检查结果是否合理。

运行：python labs/surround/s3_search_vec.py --text "a pedestrian crossing the street at night"
      python labs/surround/s3_search_vec.py --image-index 10
      python labs/surround/s3_search_vec.py --text "rainy road" --k 12
"""
import argparse
import os

import faiss
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
plt.rcParams["font.sans-serif"] = ["PingFang SC", "Arial Unicode MS", "Heiti SC", "DejaVu Sans"]  # 中文标题不显示成方框
plt.rcParams["axes.unicode_minus"] = False
import numpy as np
import pandas as pd
import torch
from PIL import Image

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--text", default="")
ap.add_argument("--image-index", type=int, default=-1, help="用第几张已入库图片做查询")
ap.add_argument("--k", type=int, default=9)
args = ap.parse_args()

meta = pd.read_parquet(os.path.join(E.OUT, "embed", "embeddings.parquet"))
V = np.load(os.path.join(E.OUT, "embed", "vectors.npy"))
index = faiss.IndexFlatIP(V.shape[1])
index.add(V)

if args.text:
    import open_clip
    model, _, _ = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k")
    tok = open_clip.get_tokenizer("ViT-B-32")
    with torch.no_grad():
        q = model.encode_text(tok([args.text]))
        q = (q / q.norm(dim=-1, keepdim=True)).float().numpy()
    title, tag = f"文本：{args.text}", "text"
else:
    i = max(0, args.image_index)
    q = V[i:i + 1]
    title, tag = f"以图搜图：{meta.filename[i].split('/')[-1]}", f"img{i}"

scores, ids = index.search(q, args.k)
cols = 3
rows = (args.k + cols - 1) // cols
fig, axes = plt.subplots(rows, cols, figsize=(15, 3 * rows))
for ax, s, j in zip(axes.flat, scores[0], ids[0]):
    r = meta.iloc[j]
    ax.imshow(Image.open(os.path.join(E.NU_ROOT, r.filename)))
    ax.set_title(f"{r.scene} {r.channel}  sim={s:.3f}", fontsize=9)
    ax.axis("off")
for ax in list(axes.flat)[len(ids[0]):]:
    ax.axis("off")
fig.suptitle(title)
plt.tight_layout()
out = os.path.join(E.OUT, f"search_{tag}.jpg")
plt.savefig(out, dpi=70)
print(f"结果拼图：{out}")
for s, j in zip(scores[0], ids[0]):
    print(f"  {s:.3f}  {meta.scene[j]}  {meta.filename[j]}")
