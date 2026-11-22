#!/usr/bin/env python3
"""PySpark 场景五：分词 + packing（mapPartitions 内分区级分词，固定长度打包）。"""
import argparse
import zlib
import os
import re
import time

from pyspark.sql import SparkSession

MAX_LEN = 128


def encode(text):
    toks = re.findall(r"[\u4e00-\u9fff]|[A-Za-z0-9]+|[^\s]", text)
    return [hash(t) % 30000 for t in toks]


def need_input(path, hint):
    """输入文件缺失时给出可执行的指引，而不是裸 traceback。"""
    if not os.path.exists(path):
        raise SystemExit(f"缺少输入文件：{path}\n先运行「{hint}」产出它，再重跑本作业。")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    t0 = time.time()
    spark = SparkSession.builder.master("local[2]").appName("spark-tokenize").getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    rdd = spark.read.json(args.input).rdd.map(lambda r: r["text"])

    def part(it):
        buf, seq = [], 0
        for text in it:
            buf.extend(encode(text))
            while len(buf) >= MAX_LEN:
                yield (seq, MAX_LEN, buf[:MAX_LEN])
                buf, seq = [], seq + 1
        if buf:
            yield (seq, len(buf), buf + [0] * (MAX_LEN - len(buf)))

    out = rdd.mapPartitions(part).toDF(["seq_id", "n_tokens", "tokens"])
    out.write.mode("overwrite").parquet(args.out)
    spark.stop()
    print(f"分词 + packing → {args.out}（{int((time.time()-t0)*1000)}ms，序列长 {MAX_LEN}）")


if __name__ == "__main__":
    main()
