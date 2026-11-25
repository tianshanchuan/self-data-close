"""延展 A：KITTI 与 nuScenes 统一到同一张 3D 目标表 dwd.object_3d（车身/相机坐标系对齐、类别统一）。

坐标系差异：
  KITTI label_2 的 3D 框在"相机坐标系"：x 右、y 下、z 前；location 是框底面中心；尺寸顺序 h, w, l；
                rotation_y 绕相机 y 轴（向下）
  nuScenes 的 3D 框在"世界坐标系"：x/y 水平、z 向上；translation 是框中心；尺寸 w, l, h；朝向是四元数
统一规范（本练习约定）：车身坐标系 x 前、y 左、z 上，框中心，尺寸 (l, w, h)，yaw 绕 z 轴
  - KITTI：没有 velodyne 外参时，近似把相机坐标转成"相机所在车身"：x_ego = z_cam, y_ego = -x_cam, z_ego = -y_cam + h/2
           yaw_ego = -rotation_y - pi/2（再归一化到 [-pi, pi]）
  - nuScenes：世界 → 车身（用该关键帧 LIDAR_TOP 的自车位姿逆变换）
类别统一：car / truck / bus / pedestrian / cyclist / other

运行：python labs/surround/x_kitti_unify.py --kitti-labels ../../dataclose/datasets/data/training/label_2 --limit 2000
"""
import argparse
import glob
import math
import os

import numpy as np
import pandas as pd

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--kitti-labels", default=os.path.join(E.NU_ROOT, "training", "label_2"))
ap.add_argument("--limit", type=int, default=2000, help="读取的 KITTI 标注文件数")
args = ap.parse_args()

wrap = lambda a: (a + math.pi) % (2 * math.pi) - math.pi
KITTI_CLS = {"Car": "car", "Van": "car", "Truck": "truck", "Pedestrian": "pedestrian", "Person_sitting": "pedestrian",
             "Cyclist": "cyclist", "Tram": "other", "Misc": "other"}


def nu_cls(name):
    for pre, c in (("human.pedestrian", "pedestrian"), ("vehicle.bicycle", "cyclist"), ("vehicle.motorcycle", "cyclist"),
                   ("vehicle.car", "car"), ("vehicle.truck", "truck"), ("vehicle.bus", "bus")):
        if name.startswith(pre):
            return c
    return "other"


rows = []
# ── KITTI ──
for p in sorted(glob.glob(os.path.join(args.kitti_labels, "*.txt")))[: args.limit]:
    frame = os.path.basename(p)[:-4]
    for line in open(p):
        f = line.split()
        if len(f) < 15 or f[0] == "DontCare":
            continue
        h, w, l = map(float, f[8:11])
        x, y, z = map(float, f[11:14])
        ry = float(f[14])
        rows.append({"source": "kitti", "frame": frame, "cls": KITTI_CLS.get(f[0], "other"),
                     "x": z, "y": -x, "z": -y + h / 2, "l": l, "w": w, "h": h, "yaw": wrap(-ry - math.pi / 2)})

# ── nuScenes ──
ego = E.index("ego_pose")
inst, cat = E.index("instance"), E.index("category")
df = E.sample_data_flat()
lid = df[(df.channel == "LIDAR_TOP") & df.is_key_frame].set_index("sample_token")
for a in E.table("sample_annotation"):
    if a["sample_token"] not in lid.index:
        continue
    e = ego[lid.loc[a["sample_token"], "ego_pose_token"]]
    R = E.quat_to_R(e["rotation"])
    c = R.T @ (np.array(a["translation"]) - np.array(e["translation"]))      # 世界 → 车身
    yaw = wrap(E.yaw_of(a["rotation"]) - E.yaw_of(e["rotation"]))
    w, l, h = a["size"]
    rows.append({"source": "nuscenes", "frame": a["sample_token"], "cls": nu_cls(cat[inst[a["instance_token"]]["category_token"]]["name"]),
                 "x": c[0], "y": c[1], "z": c[2], "l": l, "w": w, "h": h, "yaw": yaw})

obj = pd.DataFrame(rows)
obj["dist_m"] = np.hypot(obj.x, obj.y).round(2)
for col in ("x", "y", "z", "l", "w", "h", "yaw"):
    obj[col] = obj[col].astype(float).round(3)
print(obj.groupby(["source", "cls"]).size().unstack(fill_value=0))
print("\n距离分布（米）：")
print(obj.groupby("source").dist_m.describe(percentiles=[.5, .9]).round(1))
print("\n车辆尺寸中位数（l, w, h）：")
print(obj[obj.cls == "car"].groupby("source")[["l", "w", "h"]].median().round(2))
E.to_iceberg(obj, "dwd.object_3d", ["source"])
