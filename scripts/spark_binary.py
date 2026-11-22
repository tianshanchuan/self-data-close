#!/usr/bin/env python3
"""PySpark 场景一：binaryFile 读图像 + mapPartitions 内解码算感知哈希 → Parquet。"""
import argparse
import json
import time

from pyspark.sql import SparkSession
from pyspark.sql import types as T


def dhash(path_bytes):
    import io
    import numpy as np
    from PIL import Image

    img = Image.open(io.BytesIO(path_bytes)).convert("L").resize((9, 8), Image.LANCZOS)
    a = np.asarray(img, dtype=np.int16)
    diff = a[:, 1:] > a[:, :-1]
    return "".join("1" if b else "0" for b in diff.flatten())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    t0 = time.time()
    spark = SparkSession.builder.master("local[2]").appName("spark-binary").getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    schema = T.StructType([T.StructField("path", T.StringType()), T.StructField("content", T.BinaryType())])
    df = spark.read.format("binaryFile").load(args.images).cache()
    n = df.count()

    def part(it):
        for row in it:
            yield (row.path, dhash(row.content), len(row.content))

    out = df.rdd.mapPartitions(part).toDF(["path", "phash", "bytes"])
    out.write.mode("overwrite").parquet(args.out)
    spark.stop()
    print(f"binaryFile 读取 {n} 张图，mapPartitions 解码算 phash → {args.out}（{int((time.time()-t0)*1000)}ms）")


if __name__ == "__main__":
    main()
