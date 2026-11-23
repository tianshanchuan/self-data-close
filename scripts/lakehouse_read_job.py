#!/usr/bin/env python3
"""容器内 PySpark 任务：从湖仓（Iceberg 表 + MinIO 对象）并行读取数据集样本。

运行方式：spark-submit（在 spark-iceberg 容器内执行），由宿主机 lakehouse_read.py 调度。
- 用 Spark SQL 读 Iceberg 表（raw.dataset_images / raw.dataset_manifest），这是"元数据入口"；
- 每个分区内用 pyarrow 原生 S3 客户端多线程读取图片对象（真正的字节读取），
  校验对象存在、字节数与 Iceberg 表登记一致——这是下游消费方对湖仓数据的并行校验；
- 结果写 /tmp/sdc_read_report.json（宿主机负责拷回并落盘）。
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pyarrow.fs as afs
from pyspark.sql import SparkSession

S3_ENDPOINT = "http://minio:9000"
S3_KEY = os.environ.get("MINIO_ROOT_USER", "admin")
S3_SECRET = os.environ.get("MINIO_ROOT_PASSWORD", "password")


def read_partition(rows):
    """分区级并行读取：线程池内从 MinIO 拉取对象字节并校验。"""
    s3 = afs.S3FileSystem(endpoint_override=S3_ENDPOINT, access_key=S3_KEY,
                          secret_key=S3_SECRET, region="us-east-1")
    out = []

    def one(r):
        path = r["s3_uri"].replace("s3://", "", 1)
        try:
            info = s3.get_file_info(path)
            if info.size is None:
                return (r["file_name"], 0, False, "对象不存在")
            with s3.open_input_stream(path) as st:
                data = st.read()
            return (r["file_name"], len(data), len(data) == r["bytes"], None)
        except Exception as e:  # noqa: BLE001
            return (r["file_name"], 0, False, str(e)[:160])

    with ThreadPoolExecutor(max_workers=8) as ex:
        out = list(ex.map(one, rows))
    return out


def main():
    report_path = sys.argv[1] if len(sys.argv) > 1 else "/tmp/sdc_read_report.json"
    node = sys.argv[2] if len(sys.argv) > 2 else ""
    version = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    cond = f" WHERE dataset_node = '{node}' AND dataset_version = {version}" if node else ""
    t0 = time.time()
    spark = (
        SparkSession.builder.appName("lakehouse-read-parallel")
        .master("local[4]")
        .config("spark.sql.shuffle.partitions", "4")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")

    manifest_rows = spark.sql(
        "SELECT image_id, file_name, width, height, n_boxes, split FROM demo.raw.dataset_manifest" + cond
    ).collect()
    if not manifest_rows:
        print(f"湖仓里没有该数据集版本（{node} v{version}）：先对它运行「数据集入湖」")
        sys.exit(3)
    image_df = spark.sql(
        "SELECT image_id, file_name, split, s3_uri, bytes FROM demo.raw.dataset_images" + cond
    )
    image_rows = image_df.collect()
    splits = [
        {"split": r[0], "images": r[1], "boxes": r[2]}
        for r in spark.sql(
            "SELECT split, count(*) AS images, sum(n_boxes) AS boxes "
            "FROM demo.raw.dataset_manifest" + cond + " GROUP BY split ORDER BY split"
        ).collect()
    ]

    # 分区并行读取对象字节；每个分区内部再线程池并行
    part_results = image_df.rdd.mapPartitions(read_partition).collect()
    ok = sum(1 for r in part_results if r[2])
    fail = [r for r in part_results if not r[2]]
    bytes_ok = sum(r[1] for r in part_results if r[2])

    report = {
        "task": "湖仓并行读取（PySpark + MinIO 对象直读）",
        "engine": "Spark " + spark.version,
        "dataset": {"node": node, "version": version},
        "manifestRows": len(manifest_rows),
        "imageRows": len(image_rows),
        "splits": splits,
        "objectsRead": ok,
        "objectsFailed": len(fail),
        "bytesVerified": bytes_ok,
        "failures": [{"file": f[0], "error": f[3]} for f in fail[:5]],
        "partitions": len(part_results) and image_df.rdd.getNumPartitions(),
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # 供宿主机导出用：逐对象清单
    with open(sys.argv[4] if len(sys.argv) > 4 else "/tmp/sdc_images_export.jsonl", "w", encoding="utf-8") as f:
        for r in image_rows:
            f.write(json.dumps({"file_name": r["file_name"], "split": r["split"],
                                "s3_uri": r["s3_uri"], "bytes": r["bytes"]},
                               ensure_ascii=False) + "\n")

    print(f"spark read: manifest={len(manifest_rows)} images={len(image_rows)} "
          f"objects_ok={ok} bytes={bytes_ok}")
    spark.stop()
    if fail:
        print(f"存在 {len(fail)} 个对象读取失败")
        sys.exit(2)


if __name__ == "__main__":
    main()
