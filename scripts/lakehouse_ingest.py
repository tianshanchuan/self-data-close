#!/usr/bin/env python3
"""数据集入湖（版本化）：把某个数据集版本写入湖仓（MinIO 对象 + Iceberg 表 + REST catalog）。

链路（bronze/silver/gold）：
  manifest.parquet ──Spark SQL──> iceberg.raw.dataset_manifest   （按 dataset_node, dataset_version, split 分区）
  images/annotations ──对象──> s3://warehouse/raw/<node>/v<N>/… ；iceberg.raw.dataset_images 只存指针
                                  iceberg.staging.dataset_split_stats（按版本 × split 聚合）
                                  iceberg.marts.dataset_quality     （版本内分片占比）

版本化（第三档修复）：
- 同一 (node, version) 重复入湖：先删该分区再写，幂等；不同版本并存，可按版本查询；
- 每次入湖给 raw 表打 Iceberg tag：ds_<node>_v<N>；
- 首次遇到旧口径表（没有 dataset_version 列）时一次性重建；
- 评测指标不再从实时 eval/ 目录摊平进湖（那会混入演示与旧格式数据），闭环产物改由 lakehouse.loop 按版本入湖。
"""
import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

from _common import write_json_atomic
from _lake import dataset_identity, loop_ddl_sql, run, safe_tag, spark_sql, sql_str, table_columns, trino_query

# B2：凭据与端点统一从 .env 读（MINIO_ROOT_* 与湖仓栈容器、Trino、导出脚本同一组；旧变量名仍兼容）
S3_ENDPOINT = os.environ.get("MINIO_ENDPOINT", "http://127.0.0.1:9000")
S3_KEY = os.environ.get("MINIO_ROOT_USER") or os.environ.get("MINIO_ACCESS_KEY", "admin")
S3_SECRET = os.environ.get("MINIO_ROOT_PASSWORD") or os.environ.get("MINIO_SECRET_KEY", "password")
BUCKET = "warehouse"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-dir", required=True, help="数据集版本目录（dataset.coco / dataset.extend 的快照，含 manifest.parquet）")
    ap.add_argument("--out", required=True, help="ingest_report.json")
    args = ap.parse_args()

    t0 = time.time()
    dataset_dir = os.path.abspath(args.dataset_dir)
    manifest = os.path.join(dataset_dir, "manifest.parquet")
    if not os.path.isfile(manifest):
        raise SystemExit(f"缺少 manifest.parquet：{manifest}（先运行建集作业）")
    if run(["docker", "inspect", "spark-iceberg"], timeout=30).returncode != 0:
        raise SystemExit("湖仓栈未启动：先运行存储站「启动湖仓栈」。")
    node, version = dataset_identity(dataset_dir)
    run_id = os.environ.get("SDC_RUN_ID", "")
    node_dir = node.replace(".", "_")
    prefix = f"raw/{node_dir}/v{version}/"
    print(f"入湖数据集：{node} v{version} → s3://{BUCKET}/{prefix}")

    import pyarrow.fs as afs
    import pyarrow.parquet as pq

    rows = pq.read_table(manifest).to_pylist()
    split_of = {r["file_name"]: r["split"] for r in rows}
    id_of = {r["file_name"]: int(r["image_id"]) for r in rows}
    images_dir = os.path.join(dataset_dir, "images")
    ann_dir = os.path.join(dataset_dir, "annotations")

    s3 = afs.S3FileSystem(endpoint_override=S3_ENDPOINT, access_key=S3_KEY, secret_key=S3_SECRET, region="us-east-1")
    errors = []

    def put(pairs):
        out = []
        for local, key in pairs:
            try:
                data = open(local, "rb").read()
                with s3.open_output_stream(f"{BUCKET}/{key}") as st:
                    st.write(data)
                out.append((local, key, len(data), hashlib.sha1(data).hexdigest()[:16]))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{local}: {e}")
        return out

    # B5：同 (节点, 版本) 重入湖：表分区会先删后写，对象前缀也要先清空——
    # 否则切分变化后旧图片 / 标注残留在 MinIO，表与对象不再一一对应
    try:
        old = [i.path for i in s3.get_file_info(afs.FileSelector(f"{BUCKET}/{prefix}", recursive=True, allow_not_found=True)) if i.type.name == "File"]
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"列出旧对象失败（{e}）：为避免残留，停止入湖")
    if old:
        print(f"清理该版本前缀下的旧对象 {len(old)} 个：s3://{BUCKET}/{prefix}")
        for k in old:
            s3.delete_file(k)

    jobs = []
    for r in rows:  # 只上传 manifest 引用的样本，保证「表与对象一一对应」
        p = os.path.join(images_dir, r["file_name"])
        if os.path.isfile(p):
            jobs.append((p, f"{prefix}images/{r['split']}/{r['file_name']}"))
    if os.path.isdir(ann_dir):
        for name in sorted(os.listdir(ann_dir)):
            if name.endswith(".json"):
                jobs.append((os.path.join(ann_dir, name), f"{prefix}annotations/{name}"))
    # 元数据也入湖：下游导出完全从湖重建，不再回读本地数据集目录
    for name in ("manifest.parquet", "DATASET_CARD.md", "build_report.json"):
        lp = os.path.join(dataset_dir, name)
        if os.path.isfile(lp):
            jobs.append((lp, f"{prefix}meta/{name}"))
    uploaded = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for chunk in ex.map(put, [jobs[i:i + 8] for i in range(0, len(jobs), 8)]):
            uploaded.extend(chunk)
    if errors:
        raise SystemExit("对象上传失败：" + "; ".join(errors[:3]))

    img_rows = [{
        "image_id": id_of.get(os.path.basename(local), 0), "file_name": os.path.basename(local),
        "split": split_of.get(os.path.basename(local), "train"), "s3_uri": f"s3://{BUCKET}/{key}", "bytes": size, "sha16": sha,
    } for local, key, size, sha in uploaded if "/images/" in key]
    with open("/tmp/sdc_images_rows.jsonl", "w", encoding="utf-8") as f:
        for r in img_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    legacy = []
    for t in ("dataset_manifest", "dataset_images"):
        cols = table_columns("raw", t)
        if cols and "dataset_version" not in cols:
            legacy.append(t)
    create = {
        "dataset_manifest": "image_id bigint, file_name string, width int, height int, n_boxes int, split string, "
                            "dataset_node string, dataset_version int, ingest_run string",
        "dataset_images": "image_id bigint, file_name string, split string, s3_uri string, bytes bigint, sha16 string, "
                          "dataset_node string, dataset_version int, ingest_run string",
    }
    where = f"dataset_node = {sql_str(node)} AND dataset_version = {int(version)}"
    lit = f"{sql_str(node)}, {int(version)}, {sql_str(run_id)}"
    sql = ["CREATE SCHEMA IF NOT EXISTS demo.raw;", "CREATE SCHEMA IF NOT EXISTS demo.staging;"]
    for t, cols in create.items():
        verb = "CREATE OR REPLACE TABLE" if t in legacy else "CREATE TABLE IF NOT EXISTS"
        sql.append(f"{verb} demo.raw.{t} ({cols}) USING iceberg PARTITIONED BY (dataset_node, dataset_version, split) "
                   "TBLPROPERTIES ('format-version'='2');")
        sql.append(f"DELETE FROM demo.raw.{t} WHERE {where};")
    sql += [
        "CREATE OR REPLACE TEMPORARY VIEW sdc_manifest USING parquet OPTIONS (path '/tmp/sdc_manifest.parquet');",
        f"INSERT INTO demo.raw.dataset_manifest SELECT CAST(image_id AS bigint), file_name, CAST(width AS int), CAST(height AS int), "
        f"CAST(n_boxes AS int), split, {lit} FROM sdc_manifest;",
        "CREATE OR REPLACE TEMPORARY VIEW sdc_images USING json OPTIONS (path '/tmp/sdc_images_rows.jsonl');",
        f"INSERT INTO demo.raw.dataset_images SELECT CAST(image_id AS bigint), file_name, split, s3_uri, CAST(bytes AS bigint), sha16, {lit} FROM sdc_images;",
        """CREATE OR REPLACE TABLE demo.staging.dataset_split_stats USING iceberg AS
SELECT dataset_node, dataset_version, split, count(*) AS images, sum(n_boxes) AS boxes,
       round(avg(n_boxes), 2) AS avg_boxes, max(n_boxes) AS max_boxes
FROM demo.raw.dataset_manifest GROUP BY dataset_node, dataset_version, split;""",
        "CREATE SCHEMA IF NOT EXISTS demo.marts;",
        """CREATE OR REPLACE TABLE demo.marts.dataset_quality USING iceberg AS
SELECT dataset_node, dataset_version, split, images, boxes,
       round(images * 100.0 / sum(images) OVER (PARTITION BY dataset_node, dataset_version), 2) AS image_share_pct,
       round(boxes * 100.0 / sum(boxes) OVER (PARTITION BY dataset_node, dataset_version), 2) AS box_share_pct
FROM demo.staging.dataset_split_stats;""",
        loop_ddl_sql(),  # 闭环产物表先建好（空表也行），dbt 门禁才不会因表不存在失败
    ]
    print("提交 Spark SQL（Bronze→Silver→Gold，按版本幂等写入）…")
    spark_sql("\n".join(sql), files=[(manifest, "/tmp/sdc_manifest.parquet"), ("/tmp/sdc_images_rows.jsonl", "/tmp/sdc_images_rows.jsonl")], name="sdc_ingest")

    tag = safe_tag(node, version)
    tag_ok = True
    try:
        spark_sql("\n".join(f"ALTER TABLE demo.raw.{t} CREATE OR REPLACE TAG `{tag}`;" for t in create), name="sdc_tag", timeout=300)
    except SystemExit as e:
        tag_ok = False
        print(f"⚠ 打 Iceberg tag 失败（不影响入湖，可能是 Iceberg 版本不支持 tag）：{e}")

    report_tables = []
    for full, layer, short, ns, versioned in [
        ("iceberg.raw.dataset_manifest", "bronze", "dataset_manifest", "raw", True),
        ("iceberg.raw.dataset_images", "bronze", "dataset_images", "raw", True),
        ("iceberg.staging.dataset_split_stats", "silver", "dataset_split_stats", "staging", True),
        ("iceberg.marts.dataset_quality", "gold", "dataset_quality", "marts", True),
    ]:
        cond = f" WHERE dataset_node = {sql_str(node)} AND dataset_version = {int(version)}" if versioned else ""
        n = trino_query(f"SELECT count(*) FROM {full}{cond}")[0][0]
        total = trino_query(f"SELECT count(*) FROM {full}")[0][0]
        versions = trino_query(f"SELECT count(DISTINCT concat(dataset_node, ':', CAST(dataset_version AS varchar))) FROM {full}")[0][0]
        files, location = 0, ""
        try:
            fr = trino_query(f'SELECT count(*), max("file_path") FROM iceberg.{ns}."{short}$files"')
            files, location = int(fr[0][0]), str(fr[0][1] or "")
        except Exception:  # noqa: BLE001
            pass
        report_tables.append({"table": full, "layer": layer, "rows": int(n), "rowsAllVersions": int(total),
                              "versions": int(versions), "files": files, "location": location})
    if report_tables[0]["rows"] != len(rows):
        raise SystemExit(f"入湖校验失败：manifest {len(rows)} 行，表里该版本 {report_tables[0]['rows']} 行")

    report = {
        "task": "数据集入湖（版本化）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "dataset": {"node": node, "version": version, "dir": dataset_dir, "manifestRows": len(rows)},
        "layers": report_tables,
        "objects": {"prefix": f"s3://{BUCKET}/{prefix}", "uploaded": len(uploaded), "images": len(img_rows),
                    "annotations": len(uploaded) - len(img_rows), "totalBytes": sum(u[2] for u in uploaded)},
        "icebergTag": tag if tag_ok else None,
        "migratedLegacyTables": legacy,
        "query": f"SELECT * FROM iceberg.raw.dataset_manifest WHERE dataset_node = '{node}' AND dataset_version = {version}",
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    write_json_atomic(args.out, report)
    print(f"入湖完成：{node} v{version}：" + ", ".join(f"{t['table']}={t['rows']} 行（全版本 {t['rowsAllVersions']}）" for t in report_tables))
    print(f"报告 {args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
