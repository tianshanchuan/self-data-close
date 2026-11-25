"""阶段 2.2：时间同步与位姿质量的完整分布，写成 Iceberg 表 dwd.frame_sync 和 dwd.sweep_intervals。

dwd.frame_sync（每个关键帧一行）：6 路相机是否齐全、每路相机与激光雷达的时间差、最大时间差、
                                  自车相邻关键帧位移、标定/位姿是否齐全
dwd.sweep_intervals（每个通道每个文件一行）：同一通道相邻两帧的时间间隔（含 sweeps），
                                  用来检查时间戳是否单调、帧率是否稳定、有没有丢帧

运行：python labs/surround/s2_sync_stats.py
"""
import math
import os

import numpy as np
import pandas as pd

import lab_env as E

df = E.sample_data_flat()
ego = E.index("ego_pose")
scenes = E.index("scene")

# ── 关键帧级同步表 ────────────────────────────────────────────────
key = df[df.is_key_frame]
rows, prev_xy = [], {}
for s in sorted(E.table("sample"), key=lambda x: x["timestamp"]):
    g = key[key.sample_token == s["token"]].set_index("channel")
    sc = scenes[s["scene_token"]]["name"]
    lidar_ts = int(g.loc["LIDAR_TOP", "timestamp"]) if "LIDAR_TOP" in g.index else None
    rec = {"scene": sc, "sample_token": s["token"], "timestamp": int(s["timestamp"]),
           "n_cams": int(sum(c in g.index for c in E.CAMS)), "has_lidar": lidar_ts is not None}
    for c in E.CAMS:
        rec[f"dt_{c.lower()}_ms"] = round((int(g.loc[c, "timestamp"]) - lidar_ts) / 1000, 2) if (c in g.index and lidar_ts) else None
    dts = [abs(rec[f"dt_{c.lower()}_ms"]) for c in E.CAMS if rec[f"dt_{c.lower()}_ms"] is not None]
    rec["max_abs_dt_ms"] = max(dts) if dts else None
    e = ego.get(g.loc["LIDAR_TOP", "ego_pose_token"]) if lidar_ts else None
    rec["has_ego_pose"] = e is not None
    if e:
        xy = e["translation"][:2]
        rec["ego_jump_m"] = round(math.dist(xy, prev_xy[sc]), 3) if sc in prev_xy else None
        prev_xy[sc] = xy
    else:
        rec["ego_jump_m"] = None
    rows.append(rec)
fs = pd.DataFrame(rows)

# ── 每通道帧间隔（含 sweeps）──────────────────────────────────────
iv = df.sort_values(["scene", "channel", "timestamp"]).copy()
iv["interval_ms"] = iv.groupby(["scene", "channel"]).timestamp.diff() / 1000
iv = iv[["scene", "channel", "modality", "timestamp", "is_key_frame", "interval_ms"]]

print("相机-激光雷达最大时间差（ms）分位数：")
print(fs.max_abs_dt_ms.describe(percentiles=[.5, .9, .95, .99]).round(2).to_string())
print("\n各通道帧间隔（ms）中位数 / p99 / 最大，及非正间隔（时间戳不单调）个数：")
s = iv.dropna().groupby("channel").interval_ms
print(pd.DataFrame({"median": s.median(), "p99": s.quantile(.99), "max": s.max(),
                    "non_positive": s.apply(lambda x: int((x <= 0).sum()))}).round(1).to_string())

os.makedirs(os.path.join(E.OUT, "sync"), exist_ok=True)
fs.to_parquet(os.path.join(E.OUT, "sync", "frame_sync.parquet"), index=False)
E.to_iceberg(fs, "dwd.frame_sync", ["scene"])
E.to_iceberg(iv, "dwd.sweep_intervals", ["channel"])
