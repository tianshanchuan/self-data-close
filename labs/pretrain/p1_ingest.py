"""第 1 步：从 FineWeb 流式取 N 篇网页（默认 10 万篇），建文档表。

为什么流式：sample-10BT 有约 1500 万篇、几十 GB，流式读取只拉需要的前 N 篇。
每篇记录：doc_id、正文、url、域名、dump（CommonCrawl 抓取批次）、字符数、正文 sha1。
同时留出 2000 篇作为"固定验证集"（第 7 步所有对比实验都在它上面算 loss，必须和训练数据完全隔离）。

运行：python labs/pretrain/p1_ingest.py --n 100000
      python labs/pretrain/p1_ingest.py --n 100000 --to-iceberg      （元数据列写入 iceberg.pretrain.docs_raw）
国内网络：export HF_ENDPOINT=https://hf-mirror.com 后再运行
"""
import argparse  # 命令行参数解析
import hashlib  # 计算 sha1 指纹
import os
import time
from urllib.parse import urlparse  # 解析 URL，取出域名

import pandas as pd

import p_env as E

ap = argparse.ArgumentParser()  # 让脚本支持 --n 100000 这类参数
ap.add_argument("--n", type=int, default=100000)  # type=int 把命令行里的字符串转成整数
ap.add_argument("--val", type=int, default=2000, help="留作固定验证集的篇数（取在训练池之后，不重叠）")
ap.add_argument("--config", default="sample-10BT")  # FineWeb 子集名：官方抽样的约 100 亿 token 版本
ap.add_argument("--to-iceberg", action="store_true")  # store_true：命令里写了这个开关就是 True，没写就是 False
args = ap.parse_args()  # 之后用 args.n、args.to_iceberg 取值（参数名里的 - 自动变成 _）

from datasets import load_dataset  # Hugging Face 数据集库；放在参数解析之后导入，运行 --help 时不用等它加载

t0 = time.time()  # 记录开始时间，用来算耗时
ds = load_dataset("HuggingFaceFW/fineweb", name=args.config, split="train", streaming=True)  # streaming=True：边下载边读，不把整个数据集下载到本地
rows = []
for i, r in enumerate(ds):  # enumerate 同时给出序号 i 和每条记录 r
    if i >= args.n + args.val:
        break  # 取够"训练池 + 验证集"就停
    text = r["text"]
    rows.append({"doc_id": r["id"], "text": text, "url": r["url"], "domain": urlparse(r["url"]).netloc.lower().removeprefix("www."),  # netloc 是 URL 的域名部分；removeprefix 去掉开头的 www.
                 "dump": r["dump"], "n_chars": len(text), "sha1": hashlib.sha1(text.encode("utf-8")).hexdigest()})  # sha1 是正文指纹；encode 先把字符串转成字节，hexdigest 得到十六进制字符串
    if (i + 1) % 10000 == 0:  # % 取余：每 1 万篇打印一次进度
        print(f"  已取 {i + 1} 篇，{time.time() - t0:.0f}s")  # :.0f 保留 0 位小数
df = pd.DataFrame(rows)  # 字典列表转成表格，每个字典是一行
val = df.iloc[args.n:].reset_index(drop=True)  # 最后 2000 篇作固定验证集；reset_index(drop=True) 行号重新从 0 开始，丢掉旧行号
df = df.iloc[: args.n].reset_index(drop=True)  # 前 n 篇作训练候选池
val.to_parquet(os.path.join(E.STEP["01_raw"], "heldout_val.parquet"), index=False)
E.write_docs(df, "01_raw")  # 每 2 万篇一个分片写出
print(f"训练候选池 {len(df)} 篇 · 固定验证集 {len(val)} 篇 · 总字符 {df.n_chars.sum() / 1e6:.0f}M · 耗时 {time.time() - t0:.0f}s")  # df.n_chars 等价于 df["n_chars"]；1e6 即一百万
print(f"字符数分位数：{df.n_chars.quantile([.1, .5, .9, .99]).astype(int).to_dict()}")  # quantile 一次算多个分位数；.1 就是 0.1
print(f"域名数 {df.domain.nunique()}，最多的 5 个：{df.domain.value_counts().head(5).to_dict()}")  # nunique 不重复值个数；value_counts 计数并从多到少排序
print(f"dump 批次：{df.dump.value_counts().head(5).to_dict()}")
if args.to_iceberg:
    E.to_iceberg_many([(df.drop(columns="text"), "pretrain.docs_raw", None), (val.drop(columns="text"), "pretrain.heldout_val", None)])  # 候选池和固定验证集的元数据一次写入（不含正文）；dbt 用验证集检查泄漏
