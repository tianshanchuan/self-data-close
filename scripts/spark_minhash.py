#!/usr/bin/env python3
"""PySpark 场景四：MinHashLSH 近似去重（Spark 内置实现，与 Python 版对比）。"""
import argparse
import time

from pyspark.ml.feature import HashingTF, MinHashLSH
from pyspark.sql import SparkSession, functions as F
from pyspark.sql.types import ArrayType, StringType


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--threshold", type=float, default=0.8)
    args = ap.parse_args()

    t0 = time.time()
    spark = SparkSession.builder.master("local[2]").appName("spark-minhash").getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    df = spark.read.json(args.input).select("id", "text")
    token_udf = F.udf(lambda t: list({t[i:i + 5] for i in range(max(0, len(t) - 4))}), ArrayType(StringType()))
    df = df.withColumn("tokens", token_udf("text"))
    df = df.filter(F.size("tokens") > 0)
    df = HashingTF(inputCol="tokens", outputCol="features", numFeatures=1 << 16).transform(df)
    lsh = MinHashLSH(inputCol="features", outputCol="hashes", numHashTables=3)
    model = lsh.fit(df)
    # approxSimilarityJoin 的 threshold 是 Jaccard 距离上限，相似度 s 对应距离 1-s
    joined = model.approxSimilarityJoin(df, df, 1 - args.threshold, distCol="jaccard_distance")
    pairs = (
        joined.select(
            F.col("datasetA.id").alias("a"),
            F.col("datasetB.id").alias("b"),
            (1 - F.col("jaccard_distance")).alias("sim"),
        )
        .where((F.col("a") < F.col("b")) & (F.col("sim") >= args.threshold))
        .orderBy(F.col("sim").desc())
    )
    n = pairs.count()
    sample = [r.asDict() for r in pairs.limit(5).collect()]
    spark.stop()
    print(f"Spark MinHashLSH：{n} 对近似重复（jaccard ≥ {args.threshold}）")
    for s in sample:
        print(f"  {s['a']} ≈ {s['b']}  sim={s['sim']:.3f}")
    print(f"完成（{int((time.time()-t0)*1000)}ms）")


if __name__ == "__main__":
    main()
