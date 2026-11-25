"""阶段 5.2：同步统计的 PySpark 版本——和 s2_sync_stats.py 算同样的指标，用来对比单机与分布式。

思路：sample_data 读成 DataFrame → 关键帧按 sample 分组，算每路相机与 LIDAR_TOP 的时间差 → 聚合分位数。
全部用 DataFrame API（相当于 SQL），只在必要时才用 UDF——这是 PySpark 性能最好的写法。

运行（本机 local 模式，需要 JDK 17 和 pip install pyspark）：
  python labs/surround/s5_sync_pyspark.py                                   # 原始 mini
  NU_META=labs/surround/out/meta_x50 python labs/surround/s5_sync_pyspark.py
  NU_META=labs/surround/out/meta_x20_skew python labs/surround/s5_sync_pyspark.py --show-skew
运行时打开 http://localhost:4040 看 Spark UI（stage、task 耗时、shuffle 量）。
"""
import argparse
import os
import time

from pyspark.sql import SparkSession, functions as F

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--partitions", type=int, default=16)
ap.add_argument("--show-skew", action="store_true", help="打印每个 scene 的任务量，观察倾斜")
ap.add_argument("--salt", type=int, default=0, help=">0 时用加盐两阶段聚合缓解倾斜")
args = ap.parse_args()

spark = (SparkSession.builder.master("local[*]").appName("sync_stats")
         .config("spark.sql.shuffle.partitions", args.partitions).getOrCreate())
t0 = time.time()
# multiLine：nuScenes 元数据是一个大 JSON 数组
sd = spark.read.option("multiLine", True).json(os.path.join(E.NU_META, "sample_data.json"))
cs = spark.read.option("multiLine", True).json(os.path.join(E.NU_META, "calibrated_sensor.json"))
sen = spark.read.option("multiLine", True).json(os.path.join(E.NU_META, "sensor.json"))
smp = spark.read.option("multiLine", True).json(os.path.join(E.NU_META, "sample.json")).select(F.col("token").alias("sample_token"), "scene_token")

chan = cs.join(sen, cs.sensor_token == sen.token).select(cs.token.alias("cs_token"), "channel")
key = (sd.filter("is_key_frame").join(chan, sd.calibrated_sensor_token == chan.cs_token)
         .select("sample_token", "channel", "timestamp").join(smp, "sample_token"))

lidar = key.filter(F.col("channel") == "LIDAR_TOP").select("sample_token", F.col("timestamp").alias("lidar_ts"))
cams = key.filter(F.col("channel").startswith("CAM_"))
dt = (cams.join(lidar, "sample_token")
          .withColumn("abs_dt_ms", F.abs(F.col("timestamp") - F.col("lidar_ts")) / 1000))

if args.salt > 0:   # 加盐：先按 (scene, 盐) 局部聚合，再按 scene 汇总，把大 key 拆散
    dt = dt.withColumn("salt", (F.rand(7) * args.salt).cast("int"))
    per_frame = (dt.groupBy("scene_token", "salt", "sample_token").agg(F.max("abs_dt_ms").alias("max_dt"), F.count("*").alias("n_cams"))
                   .groupBy("scene_token", "sample_token").agg(F.max("max_dt").alias("max_dt"), F.sum("n_cams").alias("n_cams")))
else:
    per_frame = dt.groupBy("scene_token", "sample_token").agg(F.max("abs_dt_ms").alias("max_dt"), F.count("*").alias("n_cams"))

stats = per_frame.agg(F.count("*").alias("frames"),
                      F.expr("percentile_approx(max_dt, array(0.5, 0.95, 0.99))").alias("p50_p95_p99"),
                      F.avg(F.when(F.col("n_cams") == 6, 1.0).otherwise(0.0)).alias("full_cam_rate"))
stats.show(truncate=False)
if args.show_skew:
    per_frame.groupBy("scene_token").count().orderBy(F.desc("count")).show(5, truncate=False)
print(f"耗时 {time.time() - t0:.1f}s · 元数据 {E.NU_META}")
spark.stop()
