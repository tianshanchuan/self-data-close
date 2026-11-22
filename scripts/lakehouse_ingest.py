#!/usr/bin/env python3
"""数据集入湖：把建集产物写入湖仓（MinIO 对象存储 + Iceberg 表 + REST catalog）。

链路（对齐企业 bronze/silver/gold 分层）：
  manifest.parquet ──Spark SQL──> iceberg.raw.dataset_manifest（分区 split，数据文件落 MinIO）
                                  iceberg.staging.dataset_split_stats（按 split 聚合）
                                  iceberg.marts.dataset_quality（占比指标，供 BI/评测看板）
  eval/*.json ──Python 摊平──> iceberg.staging.eval_metrics（指标长表，Trino 直查）

表由容器内 Spark（tabular spark-iceberg，REST catalog `demo` → MinIO）写入，
随后用 Trino（catalog `iceberg`，同一个 REST）回查行数/文件数写入报告，保证"写进去、查得到"。
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CONTAINER = "spark-iceberg"
TRINO = "http://127.0.0.1:8090"
SPARK_SQL = "/opt/spark/bin/spark-sql"
S3_ENDPOINT = "http://127.0.0.1:9000"
S3_KEY = os.environ.get("MINIO_ACCESS_KEY", "admin")
S3_SECRET = os.environ.get("MINIO_SECRET_KEY", "password")


def run(cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def trino_query(sql):
    req = urllib.request.Request(
        TRINO + "/v1/statement",
        data=sql.encode(),
        headers={"X-Trino-User": "admin", "Content-Type": "text/plain"},
    )
    d = json.load(urllib.request.urlopen(req, timeout=30))
    rows = list(d.get("data") or [])
    while d.get("nextUri"):
        time.sleep(0.05)
        d = json.load(urllib.request.urlopen(urllib.request.Request(d["nextUri"], headers={"X-Trino-User": "admin"}), timeout=30))
        rows += list(d.get("data") or [])
    err = d.get("error")
    if err:
        raise RuntimeError(err.get("message", "trino error"))
    return rows


def flatten_eval(eval_dir):
    """把评估 JSON 摊平成 (source, metric, value) 行；非数值指标跳过。"""
    out = []
    def num(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    try:
        m = json.load(open(os.path.join(eval_dir, "metrics.json"), encoding="utf-8"))
        for k, v in (m.get("summary") or {}).items():
            if num(v):
                out.append({"source": "eval_metrics", "metric": k, "value": float(v)})
    except Exception:
        pass
    try:
        cp = os.path.join(eval_dir, "coco", "coco_metrics.json")
        c = json.load(open(cp if os.path.isfile(cp) else os.path.join(eval_dir, "coco_metrics.json"), encoding="utf-8"))
        for r in c.get("results") or []:
            for k in ("mAP50", "mAP50-95"):
                v = r.get(k)
                if num(v):
                    out.append({"source": "coco_" + str(r.get("label")), "metric": k, "value": float(v)})
            if num(r.get("num_predictions")):
                out.append({"source": "coco_" + str(r.get("label")), "metric": "num_predictions", "value": float(r["num_predictions"])})
        d = c.get("delta") or {}
        for k, v in d.items():
            if num(v):
                out.append({"source": "coco", "metric": "delta_" + k, "value": float(v)})
    except Exception:
        pass
    try:
        ct = json.load(open(os.path.join(eval_dir, "contamination.json"), encoding="utf-8"))
        if num(ct.get("contaminationRate")):
            out.append({"source": "contamination", "metric": "contaminationRate", "value": float(ct["contaminationRate"])})
        if num(ct.get("contaminatedEvals")):
            out.append({"source": "contamination", "metric": "contaminatedEvals", "value": float(ct["contaminatedEvals"])})
    except Exception:
        pass
    try:
        gp = os.path.join(eval_dir, "gate", "regression.json")
        rg = json.load(open(gp if os.path.isfile(gp) else os.path.join(eval_dir, "regression.json"), encoding="utf-8"))
        for k in ("delta", "threshold"):
            if num(rg.get(k)):
                out.append({"source": "regression", "metric": k, "value": float(rg[k])})
        if isinstance(rg.get("passed"), bool):
            out.append({"source": "regression", "metric": "passed", "value": 1.0 if rg["passed"] else 0.0})
    except Exception:
        pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True, help="dataset.coco 产出的 manifest.parquet")
    ap.add_argument("--images-dir", default="", help="图片目录（默认 manifest 同级的 images/）")
    ap.add_argument("--annotations-dir", default="", help="标注目录（默认 manifest 同级的 annotations/）")
    ap.add_argument("--version-tag", default="", help="对象存储目录标签（默认从快照路径 vN 推导，否则 live）")
    ap.add_argument("--eval-dir", default="", help="评测产物目录（含 metrics/coco_metrics/contamination/regression.json）")
    ap.add_argument("--out", required=True, help="ingest_report.json")
    args = ap.parse_args()

    t0 = time.time()
    manifest = os.path.abspath(args.manifest)
    if not os.path.isfile(manifest):
        raise SystemExit(f"缺少 manifest.parquet：{manifest}（先运行「COCO 检测建集」）")
    if not run(["docker", "inspect", CONTAINER], timeout=30).returncode == 0:
        raise SystemExit("湖仓栈未启动：先运行存储站「启动湖仓栈」（docker compose 起 spark-iceberg/rest/minio）。")

    # ── 上游接入：图片与标注作为对象写入 MinIO（不塞进 Iceberg 表，表里只放指针）──
    dataset_dir = os.path.dirname(manifest)
    images_dir = args.images_dir or os.path.join(dataset_dir, "images")
    annotations_dir = args.annotations_dir or os.path.join(dataset_dir, "annotations")
    version_tag = args.version_tag
    if not version_tag:
        m = re.search(r"/v(\d+)/", manifest)
        version_tag = "v" + m.group(1) if m else "live"
    object_prefix = f"raw/{version_tag}/"

    manifest_rows = []
    try:
        import pyarrow.parquet as pq
        for r in pq.read_table(manifest).to_pylist():
            manifest_rows.append(r)
    except Exception as e:
        raise SystemExit(f"读取 manifest 失败：{e}")
    split_of = {r["file_name"]: r["split"] for r in manifest_rows}

    uploaded = []
    upload_errors = []
    s3 = None
    if os.path.isdir(images_dir):
        import pyarrow.fs as afs
        s3 = afs.S3FileSystem(endpoint_override=S3_ENDPOINT, access_key=S3_KEY,
                              secret_key=S3_SECRET, region="us-east-1")
        bucket = "warehouse"

        def _put(pairs):
            out = []
            for local, key in pairs:
                try:
                    data = open(local, "rb").read()
                    s3.open_output_stream(f"{bucket}/{key}").write(data)
                    out.append((local, key, len(data)))
                except Exception as e:
                    upload_errors.append(f"{local}: {e}")
            return out

        jobs = []
        # 只上传 manifest 引用的样本：data manifest 才是下游训练/评测的权威抽样，
        # 数据集目录里可能有全量下载的未入库图片（v4 下载了 4952 张但抽样建集 50 张），
        # 不认识的图片不上传，保证 raw 层"表与对象"一一对应。
        for r in manifest_rows:
            name = r["file_name"]
            path = os.path.join(images_dir, name)
            if not os.path.isfile(path):
                continue
            split = r["split"]
            jobs.append((path, f"{object_prefix}images/{split}/{name}"))
        if os.path.isdir(annotations_dir):
            for name in sorted(os.listdir(annotations_dir)):
                if name.endswith(".json"):
                    jobs.append((os.path.join(annotations_dir, name), f"{object_prefix}annotations/{name}"))
        # 并行上传（线程池 8），真实对象存储写入
        with ThreadPoolExecutor(max_workers=8) as ex:
            for chunk in ex.map(_put, [jobs[i:i + 4] for i in range(0, len(jobs), 4)]):
                uploaded.extend(chunk)
        if upload_errors:
            raise SystemExit("对象上传失败：" + "; ".join(upload_errors[:3]))
    else:
        print(f"警告：图片目录不存在 {images_dir}，跳过对象上传")

    images_rows = []
    id_of = {r["file_name"]: int(r["image_id"]) for r in manifest_rows}
    for local, key, size in uploaded:
        name = os.path.basename(local)
        if "/images/" in key:
            images_rows.append({
                "image_id": id_of.get(name, 0),
                "file_name": name,
                "split": split_of.get(name, "train"),
                "s3_uri": f"s3://{bucket}/{key}",
                "bytes": size,
                "sha16": hashlib.sha1(open(local, "rb").read()).hexdigest()[:16],
            })
    images_jsonl = os.path.join("/tmp", "sdc_images_rows.jsonl")
    with open(images_jsonl, "w", encoding="utf-8") as f:
        for r in images_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    eval_rows = flatten_eval(args.eval_dir) if args.eval_dir else []
    eval_jsonl = os.path.join("/tmp", "sdc_eval_rows.jsonl")
    with open(eval_jsonl, "w", encoding="utf-8") as f:
        for r in eval_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    sql_parts = [
        "CREATE SCHEMA IF NOT EXISTS demo.raw;",
        # 用 CREATE OR REPLACE 而不是 DROP IF EXISTS：旧版 REST 服务对 404 的表错误体不兼容，DROP IF EXISTS 会解析失败
        """CREATE OR REPLACE TABLE demo.raw.dataset_manifest (
  image_id bigint, file_name string, width int, height int, n_boxes int, split string
) USING iceberg PARTITIONED BY (split);""",
        "CREATE OR REPLACE TEMPORARY VIEW sdc_manifest USING parquet OPTIONS (path '/tmp/sdc_manifest.parquet');",
        "INSERT INTO demo.raw.dataset_manifest SELECT * FROM sdc_manifest;",
        """CREATE OR REPLACE TABLE demo.raw.dataset_images (
  image_id bigint, file_name string, split string, s3_uri string, bytes bigint, sha16 string
) USING iceberg;""",
        "CREATE OR REPLACE TEMPORARY VIEW sdc_images USING json OPTIONS (path '/tmp/sdc_images_rows.jsonl');",
        "INSERT INTO demo.raw.dataset_images SELECT image_id, file_name, split, s3_uri, bytes, sha16 FROM sdc_images;",
        "CREATE SCHEMA IF NOT EXISTS demo.staging;",
        """CREATE OR REPLACE TABLE demo.staging.dataset_split_stats USING iceberg AS
SELECT split, count(*) AS images, sum(n_boxes) AS boxes,
       round(avg(n_boxes), 2) AS avg_boxes, max(n_boxes) AS max_boxes
FROM demo.raw.dataset_manifest GROUP BY split;""",
        "CREATE SCHEMA IF NOT EXISTS demo.marts;",
        """CREATE OR REPLACE TABLE demo.marts.dataset_quality USING iceberg AS
SELECT split, images, boxes,
       round(images * 100.0 / sum(images) OVER (), 2) AS image_share_pct,
       round(boxes * 100.0 / sum(boxes) OVER (), 2) AS box_share_pct
FROM demo.staging.dataset_split_stats;""",
    ]
    if eval_rows:
        sql_parts += [
            "CREATE OR REPLACE TABLE demo.staging.eval_metrics (source string, metric string, value double) USING iceberg;",
            "CREATE OR REPLACE TEMPORARY VIEW sdc_eval USING json OPTIONS (path '/tmp/sdc_eval_rows.jsonl');",
            "INSERT INTO demo.staging.eval_metrics SELECT source, metric, value FROM sdc_eval;",
        ]
    sql = "\n".join(sql_parts)
    sql_path = "/tmp/sdc_ingest.sql"
    with open(sql_path, "w", encoding="utf-8") as f:
        f.write(sql)

    cp1 = run(["docker", "cp", manifest, f"{CONTAINER}:/tmp/sdc_manifest.parquet"], timeout=300)
    if cp1.returncode != 0:
        raise SystemExit(f"复制 manifest 到容器失败：{(cp1.stderr or '')[-500:]}")
    if images_rows:
        cp2 = run(["docker", "cp", images_jsonl, f"{CONTAINER}:/tmp/sdc_images_rows.jsonl"], timeout=120)
        if cp2.returncode != 0:
            raise SystemExit(f"复制图片清单到容器失败：{(cp2.stderr or '')[-500:]}")
    if eval_rows:
        run(["docker", "cp", eval_jsonl, f"{CONTAINER}:/tmp/sdc_eval_rows.jsonl"], timeout=60)
    run(["docker", "cp", sql_path, f"{CONTAINER}:/tmp/sdc_ingest.sql"], timeout=60)

    print("提交 Spark SQL（Bronze→Silver→Gold）…")
    spark = run(["docker", "exec", CONTAINER, SPARK_SQL, "-f", "/tmp/sdc_ingest.sql"], timeout=900)
    out = (spark.stdout or "") + (spark.stderr or "")
    print(out[-4000:])
    if "Exception" in out or "[ERROR]" in out or spark.returncode != 0:
        raise SystemExit(f"Spark 入湖失败（退出码 {spark.returncode}），见上方日志。")

    tables = [
        ("iceberg.raw.dataset_manifest", "raw", "dataset_manifest"),
        ("iceberg.raw.dataset_images", "raw", "dataset_images"),
        ("iceberg.staging.dataset_split_stats", "silver", "dataset_split_stats"),
        ("iceberg.marts.dataset_quality", "gold", "dataset_quality"),
    ]
    if eval_rows:
        tables.append(("iceberg.staging.eval_metrics", "silver", "eval_metrics"))

    report_tables = []
    for full, layer, short in tables:
        n = trino_query(f"SELECT count(*) FROM {full}")[0][0]
        files = 0
        location = ""
        ns = full.split(".")[1]  # iceberg.<ns>.<table>
        try:
            frows = trino_query(f'SELECT count(*), max("file_path") FROM iceberg.{ns}."{short}$files"')
            files = int(frows[0][0])
            location = str(frows[0][1] or "")
        except Exception:
            pass
        report_tables.append({"table": full, "layer": layer, "rows": int(n), "files": files, "location": location})

    report = {
        "task": "数据集入湖（MinIO + Iceberg REST + Spark + Trino）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "manifest": os.path.basename(manifest),
        "layers": report_tables,
        "evalMetricsRows": len(eval_rows),
        "objects": {
            "prefix": f"s3://warehouse/{object_prefix}",
            "uploaded": len(uploaded),
            "images": len(images_rows),
            "annotations": len(uploaded) - len(images_rows),
            "totalBytes": sum(u[2] for u in uploaded),
        },
        "storage": "MinIO（s3://warehouse）· 表格式 Iceberg · catalog REST",
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"入湖完成：{', '.join(t['table'] + '=' + str(t['rows']) + ' 行' for t in report_tables)}")
    print(f"报告 {args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
