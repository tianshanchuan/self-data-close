"""公共配置与工具：所有练习脚本都 import 它。改路径、改账号只改这里（或用同名环境变量覆盖）。

约定：
- 主机上跑的 Python 脚本直接读 nuScenes 文件（NU_ROOT）。
- 写 Iceberg 表：先把 pandas 结果写成 parquet 放进"交换目录"，再让 spark-iceberg 容器里的
  spark-sql 用 CTAS 建表。交换目录是 docker compose 挂载进容器的 notebooks 目录，主机和容器都能看到。
- 查 Iceberg 表：用 Trino（和 DBeaver 连的是同一个服务）。Spark 里目录名叫 demo，Trino 里叫 iceberg。
"""
import json
import os
import subprocess
from functools import lru_cache

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.abspath(os.path.join(HERE, "..", ".."))


def _dotenv():
    """读取项目根目录 .env（只读，不改），拿 MinIO / Trino 账号与端口。"""
    out = {}
    p = os.path.join(PROJ, ".env")
    if os.path.isfile(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


_ENV = _dotenv()


def cfg(key, default=""):
    """配置优先级：环境变量 > .env > 默认值。"""
    return os.environ.get(key) or _ENV.get(key) or default


# ── 路径 ──────────────────────────────────────────────────────────
# 默认取与本仓库同级的 dataclose 目录，可用 DATACLOSE_DIR 覆盖
DATACLOSE = cfg("DATACLOSE_DIR", os.path.join(os.path.dirname(HERE), "..", "..", "..", "dataclose"))
NU_ROOT = cfg("NU_ROOT", os.path.join(DATACLOSE, "datasets", "data"))       # 含 samples/ sweeps/ v1.0-mini/
NU_META = cfg("NU_META", os.path.join(NU_ROOT, "v1.0-mini"))                # 元数据 json；坏数据实验时改指向副本
OUT = cfg("LAB_OUT", os.path.join(HERE, "out"))                              # 所有练习的本地输出
os.makedirs(OUT, exist_ok=True)
EXCHANGE_HOST = os.path.join(DATACLOSE, "platforms", "docker-spark-iceberg", "notebooks", "sdc")  # 主机侧交换目录
EXCHANGE_CT = "/home/iceberg/notebooks/notebooks/sdc"                        # 同一目录在容器内的路径
SPARK_CT = "spark-iceberg"                                                   # 湖仓栈里跑 Spark 的容器名

# ── 服务 ──────────────────────────────────────────────────────────
MINIO_ENDPOINT = cfg("MINIO_ENDPOINT", "http://127.0.0.1:9000")
MINIO_USER = cfg("MINIO_ROOT_USER", "admin")
MINIO_PASS = cfg("MINIO_ROOT_PASSWORD", "password")
BUCKET = "warehouse"
TRINO_HOST = cfg("TRINO_HOST", "127.0.0.1")
TRINO_PORT = int(cfg("TRINO_PORT", "8090"))
TRINO_USER = cfg("TRINO_USER", "admin")

CAMS = ["CAM_FRONT", "CAM_FRONT_RIGHT", "CAM_BACK_RIGHT", "CAM_BACK", "CAM_BACK_LEFT", "CAM_FRONT_LEFT"]


# ── nuScenes 元数据读取 ────────────────────────────────────────────
@lru_cache(maxsize=None)
def table(name):
    """读一张 nuScenes 元数据表（json 数组），带缓存。"""
    return json.load(open(os.path.join(NU_META, name + ".json"), encoding="utf-8"))


@lru_cache(maxsize=None)
def index(name, key="token"):
    """把元数据表按 token 建字典，方便 O(1) 查找。"""
    return {r[key]: r for r in table(name)}


@lru_cache(maxsize=None)
def calib_channel():
    """calibrated_sensor_token -> (通道名, 模态)。sample_data 只存标定 token，要靠它反查是哪路传感器。"""
    sensors = index("sensor")
    return {c["token"]: (sensors[c["sensor_token"]]["channel"], sensors[c["sensor_token"]]["modality"])
            for c in table("calibrated_sensor")}


def sample_data_flat():
    """所有 sample_data（关键帧 + sweeps）展开成一张 DataFrame，一行一个传感器文件。"""
    import pandas as pd

    ch = calib_channel()
    samples = index("sample")
    scenes = index("scene")
    rows = []
    for sd in table("sample_data"):
        channel, modality = ch[sd["calibrated_sensor_token"]]
        s = samples.get(sd["sample_token"])
        rows.append({
            "token": sd["token"], "sample_token": sd["sample_token"], "next": sd.get("next", ""),
            "scene": scenes[s["scene_token"]]["name"] if s else None,
            "channel": channel, "modality": modality,
            "timestamp": int(sd["timestamp"]),                       # 微秒
            "is_key_frame": bool(sd["is_key_frame"]),
            "filename": sd["filename"], "ego_pose_token": sd["ego_pose_token"],
            "calibrated_sensor_token": sd["calibrated_sensor_token"],
        })
    return pd.DataFrame(rows)


def quat_to_R(q_wxyz):
    """nuScenes 四元数顺序是 (w, x, y, z)；scipy 要 (x, y, z, w)。这里统一转换成 3x3 旋转矩阵。"""
    from scipy.spatial.transform import Rotation

    w, x, y, z = q_wxyz
    return Rotation.from_quat([x, y, z, w]).as_matrix()


def yaw_of(q_wxyz):
    """四元数 -> 绕 z 轴的偏航角（弧度）。"""
    import math

    w, x, y, z = q_wxyz
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


# ── 服务访问 ──────────────────────────────────────────────────────
def trino(sql):
    """在 Trino 上执行一条 SQL，返回 (列名, 行)。"""
    import trino as _t

    conn = _t.dbapi.connect(host=TRINO_HOST, port=TRINO_PORT, user=TRINO_USER, catalog="iceberg", http_scheme="http")
    cur = conn.cursor()
    cur.execute(sql)
    rows = cur.fetchall()
    cols = [d[0] for d in cur.description] if cur.description else []
    return cols, rows


def trino_df(sql):
    """Trino 查询结果转 pandas DataFrame。"""
    import pandas as pd

    cols, rows = trino(sql)
    return pd.DataFrame(rows, columns=cols)


def s3():
    """MinIO 的 pyarrow 文件系统对象（与平台入湖脚本同一种用法）。"""
    import pyarrow.fs as afs

    return afs.S3FileSystem(endpoint_override=MINIO_ENDPOINT, access_key=MINIO_USER, secret_key=MINIO_PASS, region="us-east-1")


def spark_sql(sql, timeout=1800):
    """在 spark-iceberg 容器里执行 spark-sql（可含多条以分号分隔的语句），返回标准输出。"""
    r = subprocess.run(["docker", "exec", SPARK_CT, "/opt/spark/bin/spark-sql", "-S", "-e", sql],
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError("spark-sql 失败：\n" + (r.stderr or r.stdout)[-3000:])
    return r.stdout


def to_iceberg_many(items):
    """一次 spark-sql 写多张 Iceberg 表：items = [(DataFrame, "schema.table", 分区列列表或 None), ...]。

    做法：每张表先写成 parquet 放进交换目录，再在 spark-iceberg 容器里注册成临时视图，
    最后 CREATE OR REPLACE TABLE ... AS SELECT（整表替换，便于反复练习）。所有语句合成一次 spark-sql，JVM 只启动一次。
    注意：不能写 SELECT * FROM parquet.`file://...`——容器里 Spark 的默认目录是 Iceberg REST，
    它会把 parquet 当成命名空间、把文件路径当成表名去 REST 服务查找，报 "Ambiguous URI path separator"。
    之后在 Trino / DBeaver 里用 iceberg.<schema>.<table> 查询。
    """
    os.makedirs(EXCHANGE_HOST, exist_ok=True)
    stmts, schemas = [], set()
    for df, full_table, partition_by in items:
        df = df.copy()
        for c in df.columns:
            if df[c].dtype == object and df[c].isna().all():
                df[c] = df[c].astype("string")  # 全为空的列在 parquet 里是"空类型"，Iceberg 建不了这种列，先转成字符串类型
        fn = full_table.replace(".", "__") + ".parquet"
        df.to_parquet(os.path.join(EXCHANGE_HOST, fn), index=False)
        schemas.add(full_table.split(".")[0])
        view = "sdc_src_" + full_table.replace(".", "_")
        part = f" PARTITIONED BY ({', '.join(partition_by)})" if partition_by else ""
        stmts.append(f"CREATE OR REPLACE TEMPORARY VIEW {view} USING parquet OPTIONS (path 'file://{EXCHANGE_CT}/{fn}');")
        stmts.append(f"CREATE OR REPLACE TABLE demo.{full_table} USING iceberg{part} AS SELECT * FROM {view};")
    spark_sql(" ".join(f"CREATE SCHEMA IF NOT EXISTS demo.{s};" for s in sorted(schemas)) + " " + " ".join(stmts))
    for df, full_table, _ in items:
        print(f"已写入 Iceberg 表 demo.{full_table}（Trino：iceberg.{full_table}），{len(df)} 行")


def to_iceberg(df, full_table, partition_by=None):
    """pandas DataFrame -> Iceberg 表 demo.<schema>.<table>，只写一张表时用（内部调用 to_iceberg_many）。"""
    to_iceberg_many([(df, full_table, partition_by)])
