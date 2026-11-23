#!/usr/bin/env python3
"""下游消费：从湖仓并行读取数据集，并物化为本地导出目录供训练/清洗/评测使用。

两段式：
1. 容器内 PySpark 任务（lakehouse_read_job.py）：读 Iceberg 表 + 多线程直读 MinIO 对象校验；
2. 宿主机并行下载（pyarrow S3 + 线程池）物化导出目录：
   export/coco_dataset/{images/, annotations/, manifest.parquet}

导出目录与 dataset.coco 的产物同构，下游作业可把「湖仓导出」作为输入版本钉选消费。

版本化（第三档）：只读所选数据集版本（dataset_node + dataset_version）对应的分区与对象前缀；
该版本没入湖则直接失败（不会悄悄读到别的版本）。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from _lake import dataset_identity

CONTAINER = "spark-iceberg"
SPARK_SUBMIT = "/opt/spark/bin/spark-submit"
S3_ENDPOINT = "http://127.0.0.1:9000"
S3_ENDPOINT = os.environ.get("MINIO_ENDPOINT", S3_ENDPOINT)
S3_KEY = os.environ.get("MINIO_ROOT_USER") or os.environ.get("MINIO_ACCESS_KEY", "admin")
S3_SECRET = os.environ.get("MINIO_ROOT_PASSWORD") or os.environ.get("MINIO_SECRET_KEY", "password")
BUCKET = "warehouse"


def run(cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


RID = os.environ.get("SDC_RUN_ID") or str(os.getpid())
TMP_REPORT = f"/tmp/sdc_read_report_{RID}.json"
TMP_EXPORT = f"/tmp/sdc_images_export_{RID}.jsonl"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-dir", required=True, help="数据集版本目录（决定读哪个 dataset_node / dataset_version）")
    ap.add_argument("--export", required=True, help="导出目录（与 coco_dataset 同构）")
    ap.add_argument("--out", required=True, help="read_report.json")
    args = ap.parse_args()

    t0 = time.time()
    dataset_dir = os.path.abspath(args.dataset_dir)
    node, version = dataset_identity(dataset_dir)
    version_tag = f"{node.replace('.', '_')}/v{version}"
    print(f"读取湖仓数据集：{node} v{version}")
    manifest = os.path.join(dataset_dir, "manifest.parquet")
    if not os.path.isfile(manifest):
        raise SystemExit(f"缺少 manifest.parquet：{manifest}")
    if run(["docker", "inspect", CONTAINER], timeout=30).returncode != 0:
        raise SystemExit("湖仓栈未启动：先运行存储站「启动湖仓栈」。")

    job = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lakehouse_read_job.py")
    cp = run(["docker", "cp", job, f"{CONTAINER}:/tmp/lakehouse_read_job.py"], timeout=60)
    if cp.returncode != 0:
        raise SystemExit(f"复制 Spark 任务失败：{(cp.stderr or '')[-400:]}")

    print("提交 PySpark 并行读取任务（Iceberg 表 + MinIO 对象）…")
    spark = run(["docker", "exec", "-e", f"MINIO_ROOT_USER={S3_KEY}", "-e", f"MINIO_ROOT_PASSWORD={S3_SECRET}", CONTAINER, SPARK_SUBMIT, "--master", "local[4]",
                 "/tmp/lakehouse_read_job.py", TMP_REPORT, node, str(version), TMP_EXPORT], timeout=600)
    out = (spark.stdout or "") + (spark.stderr or "")
    print(out[-2500:])
    if spark.returncode == 3:
        raise SystemExit(f"湖仓里没有 {node} v{version}：先对该版本运行「数据集入湖」，再导出")
    if spark.returncode != 0:
        raise SystemExit(f"PySpark 读取失败（退出码 {spark.returncode}）")

    res = run(["docker", "cp", f"{CONTAINER}:{TMP_REPORT}",
               TMP_REPORT], timeout=60)
    if res.returncode != 0:
        raise SystemExit("拷贝读取报告失败")
    with open(TMP_REPORT, encoding="utf-8") as f:
        read_report = json.load(f)
    res2 = run(["docker", "cp", f"{CONTAINER}:{TMP_EXPORT}",
                TMP_EXPORT], timeout=60)
    if res2.returncode != 0:
        raise SystemExit("拷贝对象清单失败")
    rows = [json.loads(line) for line in open(TMP_EXPORT, encoding="utf-8") if line.strip()]

    # ── 宿主机并行物化导出目录 ──
    import pyarrow.fs as afs

    s3 = afs.S3FileSystem(endpoint_override=S3_ENDPOINT, access_key=S3_KEY,
                          secret_key=S3_SECRET, region="us-east-1")
    if os.path.isdir(args.export):
        shutil.rmtree(args.export)
    images_dir = os.path.join(args.export, "images")
    os.makedirs(images_dir, exist_ok=True)

    # 标注文件也从对象存储取（同一前缀）
    prefix = f"{BUCKET}/raw/{version_tag}/"
    # B6：旧版本入湖时可能没有 annotations 前缀——按「没有标注」处理并提示，而不是 pyarrow 异常崩溃
    anns = [i.path for i in s3.get_file_info(afs.FileSelector(prefix + "annotations", recursive=True, allow_not_found=True))
            if i.type.name == "File"]
    if not anns:
        print(f"⚠ 湖里该版本没有标注对象（{prefix}annotations/）：多为旧版本入湖，重新入湖后可补齐")
    os.makedirs(os.path.join(args.export, "annotations"), exist_ok=True)

    errors = []

    def materialize(item):
        src, dst = item
        try:
            with s3.open_input_stream(src) as st:
                data = st.read()
            with open(dst, "wb") as f:
                f.write(data)
            return (dst, len(data))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{src}: {e}")
            return (dst, 0)

    tasks = []
    for r in rows:
        src = r["s3_uri"].replace("s3://", "", 1)
        dst = os.path.join(images_dir, r["file_name"])
        tasks.append((src, dst))
    for src in anns:
        dst = os.path.join(args.export, "annotations", os.path.basename(src))
        tasks.append((src, dst))
    written = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for st in ex.map(materialize, tasks):
            written.append(st)
    if errors:
        raise SystemExit("对象物化失败：" + "; ".join(errors[:3]))

    # 元数据从湖里取（入湖时写在 meta/ 前缀下）；旧版本入湖时没有 meta/，才退回本地目录并在报告里标出
    meta_source = {}
    for name in ("manifest.parquet", "DATASET_CARD.md", "build_report.json"):
        dst = os.path.join(args.export, name)
        key = f"{BUCKET}/raw/{version_tag}/meta/{name}"
        try:
            with s3.open_input_stream(key) as st:
                data = st.read()
            with open(dst, "wb") as f:
                f.write(data)
            meta_source[name] = "lakehouse"
        except Exception:  # noqa: BLE001
            src = os.path.join(dataset_dir, name)
            if os.path.isfile(src):
                shutil.copyfile(src, dst)
                meta_source[name] = "local-fallback"
            elif name == "manifest.parquet":
                raise SystemExit(f"湖里和本地都没有 manifest：{key}")
    if "local-fallback" in meta_source.values():
        print(f"⚠ 元数据部分来自本地目录（该版本入湖时还没写 meta/，重新入湖后可完全从湖重建）：{meta_source}")
    else:
        print("元数据（manifest / 数据卡片 / 建集报告）全部从湖仓读取")

    report = {
        "task": "湖仓并行读取与导出（下游消费）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": f"s3://{BUCKET}/raw/{version_tag}/",
        "dataset": {"node": node, "version": version},
        "sparkRead": read_report,
        "metaSource": meta_source,
        "materialized": {
            "images": len([p for (p, s) in written if "/images/" in p]),
            "annotations": len([p for (p, s) in written if "/annotations/" in p]),
            "bytes": sum(s for (_, s) in written),
            "exportDir": os.path.relpath(os.path.abspath(args.export), os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(args.out))))),
        },
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    # 报告里的导出目录用相对平台根的路径
    try:
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        exp = Path(args.export).resolve()
        report["materialized"]["exportDir"] = str(exp.relative_to(root))
    except Exception:
        pass

    # C4：先对账再落盘——对账失败也写报告，但带 ok=false 与原因，结论层据此判失败
    mismatch = report["materialized"]["images"] != read_report["imageRows"]
    report["ok"] = not mismatch
    if mismatch:
        report["error"] = f"导出图片数与湖仓登记不一致：{report['materialized']['images']} != {read_report['imageRows']}"
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"导出完成：images={report['materialized']['images']} "
          f"annotations={report['materialized']['annotations']} "
          f"bytes={report['materialized']['bytes']} -> {args.export}")
    print(f"报告 {args.out}（{report['elapsedMs']}ms）")
    if report["materialized"]["images"] != read_report["imageRows"]:
        raise SystemExit(f"导出图片数与湖仓登记不一致：{report['materialized']['images']} != {read_report['imageRows']}")


if __name__ == "__main__":
    main()
