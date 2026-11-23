#!/usr/bin/env python3
"""湖仓共享工具：容器内 Spark SQL 执行、Trino 查询、版本化表 DDL、从血缘文件解析数据集节点与版本。

版本化约定（第三档：湖仓版本化）：
- 对象前缀：s3://warehouse/raw/<node>/v<N>/{images,annotations}/ —— 不同节点（dataset.coco / dataset.extend…）不会互相覆盖；
- 表：raw/staging/marts 全部带 dataset_node、dataset_version 列并按其分区；重复入湖同一版本 = 先删该分区再写（幂等）；
- 每次入湖给表打 Iceberg tag：ds_<node>_v<N>，可 `FOR VERSION AS OF 'ds_…'` 回看当时的快照。
"""
import json
import os
import re
import subprocess
import time
import urllib.request

import _common  # noqa: F401  加载 .env

CONTAINER = "spark-iceberg"
TRINO = os.environ.get("TRINO_URL", "http://127.0.0.1:8090")
TRINO_USER = os.environ.get("TRINO_USER", "admin")
SPARK_SQL = "/opt/spark/bin/spark-sql"


def run(cmd, timeout=600):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def trino_query(sql):
    req = urllib.request.Request(TRINO + "/v1/statement", data=sql.encode(),
                                 headers={"X-Trino-User": TRINO_USER, "Content-Type": "text/plain"})
    d = json.load(urllib.request.urlopen(req, timeout=30))
    rows = list(d.get("data") or [])
    while d.get("nextUri"):
        time.sleep(0.05)
        d = json.load(urllib.request.urlopen(urllib.request.Request(d["nextUri"], headers={"X-Trino-User": TRINO_USER}), timeout=30))
        rows += list(d.get("data") or [])
    if d.get("error"):
        raise RuntimeError(d["error"].get("message", "trino error"))
    return rows


def table_columns(schema, table):
    try:
        rows = trino_query(
            f"SELECT column_name FROM iceberg.information_schema.columns WHERE table_schema='{schema}' AND table_name='{table}'"
        )
        return {r[0] for r in rows}
    except Exception:  # noqa: BLE001
        return set()


def spark_sql(sql_text, files=None, timeout=900, name="sdc"):
    """把若干本地文件 docker cp 进容器 /tmp，再用 spark-sql -f 执行；失败抛 SystemExit。"""
    if run(["docker", "inspect", CONTAINER], timeout=30).returncode != 0:
        raise SystemExit("湖仓栈未启动：先运行存储站「启动湖仓栈」。")
    for local, remote in (files or []):
        cp = run(["docker", "cp", local, f"{CONTAINER}:{remote}"], timeout=300)
        if cp.returncode != 0:
            raise SystemExit(f"复制 {local} 到容器失败：{(cp.stderr or '')[-400:]}")
    path = f"/tmp/{name}.sql"
    with open(path, "w", encoding="utf-8") as f:
        f.write(sql_text)
    run(["docker", "cp", path, f"{CONTAINER}:{path}"], timeout=60)
    res = run(["docker", "exec", CONTAINER, SPARK_SQL, "-f", path], timeout=timeout)
    out = (res.stdout or "") + (res.stderr or "")
    # C3：数据或日志里出现 "Exception" 字样不代表失败；只认退出码与 Spark SQL 的报错行
    failed_line = re.search(r"^(Error in query:|\[[A-Z_]+(\.[A-Z_]+)*\] |org\.apache\.spark\.sql\.AnalysisException|.*\bERROR SparkSQL(CLI)?Driver\b)", out, re.M)
    if res.returncode != 0 or failed_line:
        print(out[-4000:])
        raise SystemExit(f"Spark SQL 执行失败（{name}，退出码 {res.returncode}）")
    return out


def sql_str(v):
    return "'" + str(v).replace("'", "''") + "'"


def safe_tag(node, version):
    return "ds_" + re.sub(r"[^A-Za-z0-9]+", "_", str(node)).strip("_") + f"_v{int(version)}"


def dataset_identity(dataset_dir):
    """返回 (node, version)：优先读血缘文件里生效的 dataset 角色输入（可选输入生效者优先），否则从快照路径推导。"""
    lin = {}
    try:
        lin = json.load(open(os.environ.get("SDC_LINEAGE", ""), encoding="utf-8"))
    except (OSError, ValueError):
        pass
    cands = [i for i in (lin.get("inputs") or []) if i.get("role") == "dataset" and i.get("source") != "unused"]
    pick = next((i for i in cands if i.get("optional")), None) or next(iter(cands), None)
    if pick and pick.get("version"):
        return pick.get("node"), int(pick["version"])
    m = re.search(r"/assets/[^/]+/([^/]+)/v(\d+)/", os.path.abspath(dataset_dir) + "/")
    if m:
        return m.group(1), int(m.group(2))
    return "live", 0


# ── 闭环产物（marts 层）：入湖与 dbt 共用的表定义 ─────────────────────────
LOOP_DDL = {
    "eval_runs": "metrics_sha1 string, eval_run string, dataset string, weights string, baseline_kind string, baseline_weights string, "
                 "images int, map50_ft double, map50_bl double, delta double, ci_lo double, ci_hi double, ci_method string, imgsz int, loaded_at string",
    "eval_slices": "metrics_sha1 string, slice string, source string, rule string, n_img int, n_gt int, map50_ft double, map50_bl double, "
                   "delta double, ci_lo double, ci_hi double, insufficient boolean, loaded_at string",
    "gate_decisions": "metrics_sha1 string, gate_key string, target_slice string, passed boolean, failed_rules string, baseline_kind string, loaded_at string",
    "badcase_ledger": "image_id bigint, file_name string, hits int, missed int, fp int, confused int, worst_class string, slices string, "
                      "first_seen string, last_seen string, loaded_at string",
    "hard_examples": "mining_key string, pool string, image_id bigint, file_name string, strategy string, n_gt int, degrade_kind string, "
                     "target_slice string, loaded_at string",
    "requirements": "req_key string, target_slice string, target_from string, target_rule string, need_items int, related_badcases int, "
                    "baseline_delta double, baseline_ci_lo double, baseline_ci_hi double, source_slices string, loaded_at string",
    "rounds": "round int, round_key string, train_label string, train_images int, added int, baseline_kind string, delta double, "
              "ci_lo double, ci_hi double, target_slice string, target_delta double, target_ci_lo double, target_ci_hi double, "
              "gate_passed boolean, loaded_at string, experiment_key string, replica_count int, replicas_consistent boolean",
}


def loop_ddl_sql():
    parts = ["CREATE SCHEMA IF NOT EXISTS demo.marts;"]
    for t, cols in LOOP_DDL.items():
        parts.append(f"CREATE TABLE IF NOT EXISTS demo.marts.{t} ({cols}) USING iceberg TBLPROPERTIES ('format-version'='2');")
    return "\n".join(parts)
