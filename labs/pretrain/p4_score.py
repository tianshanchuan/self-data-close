"""第 4 步：语言识别 + 模型质量打分。

1) 语言识别：fastText lid.176（Facebook 公开模型，首次运行下载约 130MB），保留英文且置信度 ≥ --lang-min
2) 质量分：Hugging Face 公开的 FineWeb-Edu 分类器（HuggingFaceFW/fineweb-edu-classifier）
   用 Llama-3-70B 给网页"教育价值"打 0–5 分，再蒸馏成小模型；输出一个连续分数。
   FineWeb-Edu 用 int(round(score)) ≥ 3 作为阈值。这里把分数存下来，第 5 步按分档配比。
在 Mac MPS 上 10 万篇大约 30–60 分钟，可以先用 --limit 20000 跑通。

运行：python labs/pretrain/p4_score.py --limit 20000
"""
import argparse
import os
import urllib.request  # 下载 fastText 模型文件

import numpy as np
import torch

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--limit", type=int, default=0, help="只给前 N 篇打分（0=全部）")
ap.add_argument("--lang-min", type=float, default=0.65)  # 语言识别置信度下限
ap.add_argument("--batch", type=int, default=64)  # 打分时每批多少篇
ap.add_argument("--to-iceberg", action="store_true")
args = ap.parse_args()

df = E.read_docs("03_dedup")
df = df[df.kept].reset_index(drop=True)  # 只给去重后保留的文档打分
if args.limit:  # 0 在判断里等于 False，表示不截断
    df = df.iloc[: args.limit].reset_index(drop=True)

import fasttext  # 1) 语言识别：fastText 是 Facebook 的轻量文本分类库

lid_path = os.path.join(E.OUT, "lid.176.bin")  # 能识别 176 种语言的模型
if not os.path.isfile(lid_path):
    print("下载 fastText 语言识别模型 …")
    urllib.request.urlretrieve("https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin", lid_path)  # 下载到本地，下次直接用
lid = fasttext.load_model(lid_path)
labels, probs = lid.predict([t.replace("\n", " ")[:2000] for t in df.text], k=1)  # fastText 要求单行输入，所以换行换成空格；取前 2000 字符就够判断；k=1 只要最可能的一种语言
df["lang"] = [l[0].replace("__label__", "") for l in labels]  # 结果形如 "__label__en"，去掉前缀
df["lang_score"] = [float(p[0]) for p in probs]
print("语言分布：", df.lang.value_counts().head(5).to_dict())

from transformers import AutoModelForSequenceClassification, AutoTokenizer  # 2) 教育价值分：Hugging Face 的模型加载工具

name = "HuggingFaceFW/fineweb-edu-classifier"
tok = AutoTokenizer.from_pretrained(name)  # 分词器：把文本转成模型能读的 token 编号
dev = "mps" if torch.backends.mps.is_available() else "cpu"  # 有 Mac GPU 就用 MPS
model = AutoModelForSequenceClassification.from_pretrained(name).to(dev).eval()  # 加载模型并放到设备上；eval() 切到推理模式（关闭 dropout）
scores = []
with torch.no_grad():  # 推理不需要算梯度，省内存、更快
    for i in range(0, len(df), args.batch):
        enc = tok(list(df.text[i:i + args.batch]), truncation=True, max_length=512, padding=True, return_tensors="pt").to(dev)  # 一批文本分词：超过 512 token 截断，短的补齐到同样长度，返回 PyTorch 张量
        scores.append(model(**enc).logits.squeeze(-1).float().cpu().numpy())  # **enc 把字典展开成关键字参数；logits 是输出分数，squeeze(-1) 去掉最后一个长度为 1 的维度；cpu().numpy() 转回 numpy
        if (i // args.batch) % 50 == 0:
            print(f"\r  打分 {min(i + args.batch, len(df))}/{len(df)}", end="")  # \r 回到行首覆盖打印，end="" 不换行，形成原地刷新的进度
print()
df["edu_score"] = np.concatenate(scores).round(3)  # 把每批结果拼成一个数组
df["edu_int"] = df.edu_score.round().clip(0, 5).astype(int)  # 四舍五入取整，clip 截到 0–5 范围
df["kept"] = (df.lang == "en") & (df.lang_score >= args.lang_min)  # 只保留英文且置信度够高的
print("教育价值分档（整数）：", df[df.kept].edu_int.value_counts().sort_index().to_dict())  # sort_index 按分数从小到大排列
print(f"英文且置信度≥{args.lang_min}：{int(df.kept.sum())}/{len(df)}；其中 edu≥3：{int((df.kept & (df.edu_int >= 3)).sum())}")
E.write_docs(df, "04_scored")
if args.to_iceberg:
    E.stats_to_iceberg(df, "pretrain.docs_scored")
