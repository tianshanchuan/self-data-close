"""阶段 4.3：训练集 / 测试集泄漏检查——同场景跨切分 + 近似重复图片。

检查 1：同一个 scene 是否同时出现在 train 和 test（相邻帧几乎一样，会让指标虚高）
检查 2：dHash 近似重复：train 与 test 之间汉明距离 ≤ 阈值的图片对

运行：python labs/surround/s4_leak_check.py --dataset <数据集目录>
      python labs/surround/s4_leak_check.py --dataset <目录> --inject   （故意把一个 test 场景复制进 train，确认能查出来）
"""
import argparse
import os

import numpy as np
import pandas as pd
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument("--dataset", required=True)
ap.add_argument("--max-hamming", type=int, default=5)
ap.add_argument("--inject", action="store_true")
args = ap.parse_args()


def dhash(path, size=9):
    """差值哈希：缩成 9x8 灰度图，比较相邻像素大小，得到 64 位指纹。"""
    a = np.asarray(Image.open(path).convert("L").resize((size, size - 1)), dtype=np.int16)
    return np.packbits((a[:, 1:] > a[:, :-1]).flatten())


mf = pd.read_parquet(os.path.join(args.dataset, "manifest.parquet"))
if args.inject:
    victim = mf[mf.split == "test"].scene.iloc[0]
    extra = mf[(mf.split == "test") & (mf.scene == victim)].copy()
    extra["split"] = "train"
    mf = pd.concat([mf, extra])
    print(f"[注入] 把 test 场景 {victim} 的 {len(extra)} 张图复制进 train")

tr_sc, te_sc = set(mf[mf.split == "train"].scene), set(mf[mf.split == "test"].scene)
both = tr_sc & te_sc
print(f"检查 1 场景交叉：{'✗ ' + str(sorted(both)) if both else '✓ 无'}")

img = lambda f: os.path.join(args.dataset, "images", f)
tr = mf[mf.split == "train"].file_name.tolist()
te = mf[mf.split == "test"].file_name.tolist()
H_tr = np.stack([dhash(img(f)) for f in tr])
H_te = np.stack([dhash(img(f)) for f in te])
# 按位异或后数 1 的个数 = 汉明距离；矩阵化计算 train × test
dist = np.unpackbits(np.bitwise_xor(H_tr[:, None, :], H_te[None, :, :]), axis=-1).sum(-1)
pairs = np.argwhere(dist <= args.max_hamming)
print(f"检查 2 近似重复（汉明距离 ≤ {args.max_hamming}）：{'✗ ' + str(len(pairs)) + ' 对' if len(pairs) else '✓ 无'}")
for i, j in pairs[:5]:
    print(f"   train {tr[i]}  ~  test {te[j]}  距离 {dist[i, j]}")
