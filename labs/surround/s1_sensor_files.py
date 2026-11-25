"""阶段 1.3：建 raw.sensor_files —— 每个传感器文件一行的"文件目录表"，大文件留在存储里，表里只放元数据。

字段：场景、样本、通道、模态、时间戳、是否关键帧、相对路径、字节数、sha1、对象存储路径（规划路径）
写入：Iceberg 表 raw.sensor_files（按 channel 分区），然后用 Trino 统计各通道文件数与大小。

运行：python labs/surround/s1_sensor_files.py            （约 3 万个文件，sha1 全量约 1 分钟）
      python labs/surround/s1_sensor_files.py --no-sha1  （只取大小，几秒）
"""
import argparse
import hashlib
import os

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--no-sha1", action="store_true", help="不算 sha1（更快）")
ap.add_argument("--out", default=os.path.join(E.OUT, "sensor_files"))
args = ap.parse_args()


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


df = E.sample_data_flat()
paths = [os.path.join(E.NU_ROOT, f) for f in df.filename]
df["bytes"] = [os.path.getsize(p) if os.path.isfile(p) else -1 for p in paths]
df["sha1"] = None if args.no_sha1 else [sha1(p) if os.path.isfile(p) else None for p in paths]
df["s3_uri"] = [f"s3://{E.BUCKET}/nuscenes/raw/{f}" for f in df.filename]   # 上传时用的对象路径（见 1.4）
missing = int((df.bytes < 0).sum())
cols = ["scene", "sample_token", "channel", "modality", "timestamp", "is_key_frame", "filename", "bytes", "sha1", "s3_uri", "token"]
df = df[cols]
os.makedirs(args.out, exist_ok=True)
df.to_parquet(os.path.join(args.out, "sensor_files.parquet"), index=False)
print(f"{len(df)} 个文件，缺失 {missing} 个，合计 {df.bytes.clip(lower=0).sum()/1e9:.2f} GB")

E.to_iceberg(df, "raw.sensor_files", ["channel"])
print(E.trino_df("""
SELECT channel, is_key_frame, count(*) AS files, round(sum(bytes)/1e9, 3) AS gb
FROM iceberg.raw.sensor_files GROUP BY 1, 2 ORDER BY gb DESC
""").to_string(index=False))
