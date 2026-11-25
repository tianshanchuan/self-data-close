"""阶段 3.3：用 CLIP 给每个关键帧的相机图算向量，存成 parquet，供以图搜图和文字搜图。

模型：open_clip ViT-B-32（权重 laion2b_s34b_b79k，首次运行自动下载约 600MB），设备优先 MPS。
输出：out/embed/embeddings.parquet（sample_token, channel, filename, scene, vec[512]）和 Iceberg 表 dws.frame_embedding

运行：python labs/surround/s3_embed.py --channels CAM_FRONT          （约 400 张，Mac 上 1–3 分钟）
      python labs/surround/s3_embed.py --channels CAM_FRONT,CAM_BACK
"""
import argparse
import os

import numpy as np
import pandas as pd
import torch
from PIL import Image

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--channels", default="CAM_FRONT")
ap.add_argument("--batch", type=int, default=32)
ap.add_argument("--model", default="ViT-B-32")
ap.add_argument("--pretrained", default="laion2b_s34b_b79k")
args = ap.parse_args()

import open_clip

device = "mps" if torch.backends.mps.is_available() else "cpu"
model, _, preprocess = open_clip.create_model_and_transforms(args.model, pretrained=args.pretrained, device=device)
model.eval()

df = E.sample_data_flat()
items = df[df.is_key_frame & df.channel.isin(args.channels.split(","))].reset_index(drop=True)
vecs = []
with torch.no_grad():
    for i in range(0, len(items), args.batch):
        chunk = items.iloc[i:i + args.batch]
        x = torch.stack([preprocess(Image.open(os.path.join(E.NU_ROOT, f)).convert("RGB")) for f in chunk.filename]).to(device)
        v = model.encode_image(x)
        v = v / v.norm(dim=-1, keepdim=True)            # 归一化后，内积 = 余弦相似度
        vecs.append(v.float().cpu().numpy())
        print(f"\r{min(i + args.batch, len(items))}/{len(items)}", end="")
print()
V = np.concatenate(vecs)
out = items[["sample_token", "channel", "filename", "scene", "timestamp"]].copy()
out["vec"] = list(V.astype("float32"))
os.makedirs(os.path.join(E.OUT, "embed"), exist_ok=True)
out.to_parquet(os.path.join(E.OUT, "embed", "embeddings.parquet"), index=False)
np.save(os.path.join(E.OUT, "embed", "vectors.npy"), V.astype("float32"))
print(f"已生成 {len(out)} 个 {V.shape[1]} 维向量（{device}）")
E.to_iceberg(out.assign(vec=[v.tolist() for v in out.vec]), "dws.frame_embedding", ["channel"])
