#!/usr/bin/env python3
"""Structured Streaming：Kafka → 解析 JSON → 窗口聚合 → 控制台输出（约 15 秒后自动停止）。"""
import argparse
import time

from pyspark.sql import SparkSession, functions as F
from pyspark.sql.types import DoubleType, IntegerType, StringType, StructType


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="sensor.raw")
    ap.add_argument("--bootstrap", default="127.0.0.1:9092")
    ap.add_argument("--seconds", type=int, default=15)
    args = ap.parse_args()

    spark = (
        SparkSession.builder.master("local[2]")
        .appName("structured-streaming")
        .config("spark.jars.packages", "org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.1")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")

    schema = (
        StructType()
        .add("id", StringType())
        .add("sensor", StringType())
        .add("ts", IntegerType())
        .add("latency_ms", DoubleType())
        .add("vehicle", StringType())
    )
    df = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", args.bootstrap)
        .option("subscribe", args.topic)
        .option("startingOffsets", "earliest")
        .load()
        .select(F.from_json(F.col("value").cast("string"), schema).alias("e"))
        .select("e.*")
        .withColumn("ts_ts", F.to_timestamp(F.col("ts") / 1000))
    )
    agg = (
        df.withWatermark("ts_ts", "10 seconds")
        .groupBy(F.window("ts_ts", "5 seconds"), F.col("sensor"))
        .agg(F.count("*").alias("events"), F.round(F.avg("latency_ms"), 1).alias("avg_latency"))
    )
    query = agg.writeStream.outputMode("append").format("console").option("truncate", False).start()
    print(f"Structured Streaming 已启动，消费 {args.topic}，运行 {args.seconds}s …")
    t0 = time.time()
    while time.time() - t0 < args.seconds:
        time.sleep(1)
        if not query.isActive:
            break
    query.stop()
    print("流式查询已停止")
    spark.stop()


if __name__ == "__main__":
    main()
