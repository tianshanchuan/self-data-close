"""阶段 3.1：按 4 秒切场景片段，计算各维度标签，写成维度模型三张表。

dws.scene_clip       片段维度表：片段 ID、场景、起止时间、关键帧数、天气/时间（来自场景描述）
dws.clip_objects     片段 × 类别 的目标统计：最多同时出现的目标数、最近距离
ads.scene_tag_wide   标签宽表（一片段一行）：is_night / is_rain / motion / 行人数 / 车辆数 / 骑行者数 / 最近目标距离 …

维度设计（和数仓的维度建模一样）：
  时间维：is_night        天气维：is_rain
  行为维：motion（straight/turn_left/turn_right/stop）、平均速度
  参与者维：n_pedestrian / n_vehicle / n_cyclist（片段内单帧最大值）、最近距离

运行：python labs/surround/s3_clips.py --clip-sec 4
"""
import argparse
import math
import os
from collections import defaultdict

import numpy as np
import pandas as pd

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--clip-sec", type=float, default=4.0)
ap.add_argument("--turn-deg", type=float, default=15.0, help="片段内累计偏航角变化 ≥ 该值记为转弯")
ap.add_argument("--stop-mps", type=float, default=0.5)
args = ap.parse_args()

scenes, inst, cat, ego = E.index("scene"), E.index("instance"), E.index("category"), E.index("ego_pose")
group_of = lambda name: ("pedestrian" if name.startswith("human.pedestrian") else
                         "cyclist" if name.startswith(("vehicle.bicycle", "vehicle.motorcycle")) else
                         "vehicle" if name.startswith("vehicle.") else None)

# 每个关键帧的自车位姿（取 LIDAR_TOP 那条 sample_data 的位姿）
df = E.sample_data_flat()
lid = df[(df.channel == "LIDAR_TOP") & df.is_key_frame].set_index("sample_token")
anns = defaultdict(list)
for a in E.table("sample_annotation"):
    anns[a["sample_token"]].append(a)

clips, objs, wide = [], [], []
by_scene = defaultdict(list)
for s in E.table("sample"):
    by_scene[s["scene_token"]].append(s)
for sc_token, ss in by_scene.items():
    ss.sort(key=lambda s: s["timestamp"])
    sc = scenes[sc_token]
    desc = (sc.get("description") or "").lower()
    t0 = ss[0]["timestamp"]
    buckets = defaultdict(list)
    for s in ss:
        buckets[int((s["timestamp"] - t0) / 1e6 // args.clip_sec)].append(s)
    for k, frames in sorted(buckets.items()):
        clip_id = f"{sc['name']}_{k:03d}"
        poses = [ego[lid.loc[s["token"], "ego_pose_token"]] for s in frames if s["token"] in lid.index]
        # 行为：累计偏航角变化 + 平均速度
        yaws = [E.yaw_of(p["rotation"]) for p in poses]
        dyaw = sum(((b - a + math.pi) % (2 * math.pi) - math.pi) for a, b in zip(yaws, yaws[1:]))
        dist = sum(math.dist(a["translation"][:2], b["translation"][:2]) for a, b in zip(poses, poses[1:]))
        dur = (frames[-1]["timestamp"] - frames[0]["timestamp"]) / 1e6
        speed = dist / dur if dur > 0 else 0.0
        motion = ("stop" if speed < args.stop_mps else
                  "turn_left" if math.degrees(dyaw) >= args.turn_deg else
                  "turn_right" if math.degrees(dyaw) <= -args.turn_deg else "straight")
        # 参与者：每帧按类别计数，片段取最大；最近距离用目标中心到自车的水平距离
        per_frame = defaultdict(list)
        nearest = defaultdict(lambda: 1e9)
        for s, p in zip(frames, poses):
            cnt = defaultdict(int)
            for a in anns[s["token"]]:
                g = group_of(cat[inst[a["instance_token"]]["category_token"]]["name"])
                if not g:
                    continue
                cnt[g] += 1
                nearest[g] = min(nearest[g], math.dist(a["translation"][:2], p["translation"][:2]))
            for g in ("pedestrian", "vehicle", "cyclist"):
                per_frame[g].append(cnt[g])
        n = {g: max(v) if v else 0 for g, v in per_frame.items()}
        clips.append({"clip_id": clip_id, "scene": sc["name"], "start_ts": frames[0]["timestamp"], "end_ts": frames[-1]["timestamp"],
                      "n_frames": len(frames), "description": sc.get("description", "")})
        for g in ("pedestrian", "vehicle", "cyclist"):
            objs.append({"clip_id": clip_id, "obj_group": g, "max_count": n.get(g, 0),
                         "nearest_m": round(nearest[g], 2) if nearest[g] < 1e9 else None})
        wide.append({"clip_id": clip_id, "scene": sc["name"], "start_ts": frames[0]["timestamp"],
                     "is_night": "night" in desc, "is_rain": "rain" in desc,
                     "motion": motion, "avg_speed_mps": round(speed, 2), "yaw_change_deg": round(math.degrees(dyaw), 1),
                     "n_pedestrian": n.get("pedestrian", 0), "n_vehicle": n.get("vehicle", 0), "n_cyclist": n.get("cyclist", 0),
                     "nearest_ped_m": round(nearest["pedestrian"], 2) if nearest["pedestrian"] < 1e9 else None,
                     "first_sample_token": frames[0]["token"]})

wide = pd.DataFrame(wide)
print(f"{len(wide)} 个片段（{args.clip_sec}s/片），标签分布：")
print("  motion:", wide.motion.value_counts().to_dict())
print("  夜间片段:", int(wide.is_night.sum()), " 雨天片段:", int(wide.is_rain.sum()), " 有行人(≥3):", int((wide.n_pedestrian >= 3).sum()))
os.makedirs(os.path.join(E.OUT, "scene"), exist_ok=True)
wide.to_parquet(os.path.join(E.OUT, "scene", "scene_tag_wide.parquet"), index=False)
E.to_iceberg(pd.DataFrame(clips), "dws.scene_clip", ["scene"])
E.to_iceberg(pd.DataFrame(objs), "dws.clip_objects", ["obj_group"])
E.to_iceberg(wide, "ads.scene_tag_wide", ["scene"])
