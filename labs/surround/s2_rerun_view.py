"""阶段 2.4：用 Rerun 同时查看一个场景的 6 路相机、点云、3D 框和自车轨迹，拖动时间轴检查同步。

坐标都统一到世界坐标系；时间轴用传感器原始时间戳（秒）。
运行：python labs/surround/s2_rerun_view.py --scene scene-0061
      （会自动弹出 Rerun Viewer；若没弹出，先运行 rerun 命令再执行本脚本）
"""
import argparse
import os

import numpy as np
import rerun as rr
from PIL import Image

import lab_env as E
from s2_project_lidar import pose_T

ap = argparse.ArgumentParser()
ap.add_argument("--scene", default="scene-0061")
args = ap.parse_args()

rr.init("nuscenes_surround", spawn=True)
cs, ego, inst, cat = E.index("calibrated_sensor"), E.index("ego_pose"), E.index("instance"), E.index("category")
df = E.sample_data_flat()
key = df[(df.scene == args.scene) & df.is_key_frame].sort_values("timestamp")
if key.empty:
    raise SystemExit(f"场景不存在：{args.scene}")
traj = []
for sample_token, g in key.groupby("sample_token", sort=False):
    g = g.set_index("channel")
    for c, r in g.iterrows():
        rr.set_time_seconds("sensor_time", r.timestamp / 1e6)
        T = pose_T(ego[r.ego_pose_token]) @ pose_T(cs[r.calibrated_sensor_token])   # 传感器 -> 世界
        if c == "LIDAR_TOP":
            pts = np.fromfile(os.path.join(E.NU_ROOT, r.filename), dtype=np.float32).reshape(-1, 5)[:, :3]
            P = np.c_[pts, np.ones(len(pts))] @ T.T
            rr.log("world/lidar", rr.Points3D(P[:, :3], radii=0.04))
            pos = ego[r.ego_pose_token]["translation"]
            traj.append(pos)
            rr.log("world/ego_trajectory", rr.LineStrips3D([traj]))
        elif c in E.CAMS:
            K = np.array(cs[r.calibrated_sensor_token]["camera_intrinsic"])
            rr.log(f"world/{c}", rr.Transform3D(translation=T[:3, 3], mat3x3=T[:3, :3]))
            rr.log(f"world/{c}/image", rr.Pinhole(image_from_camera=K, width=1600, height=900))
            rr.log(f"world/{c}/image", rr.Image(np.asarray(Image.open(os.path.join(E.NU_ROOT, r.filename)))))
    # 3D 标注框（世界坐标系）
    anns = [a for a in E.table("sample_annotation") if a["sample_token"] == sample_token]
    if anns:
        from scipy.spatial.transform import Rotation
        rr.log("world/boxes", rr.Boxes3D(
            centers=[a["translation"] for a in anns],
            half_sizes=[[a["size"][1] / 2, a["size"][0] / 2, a["size"][2] / 2] for a in anns],   # nuScenes size = w,l,h
            quaternions=[rr.Quaternion(xyzw=[a["rotation"][1], a["rotation"][2], a["rotation"][3], a["rotation"][0]]) for a in anns],
            labels=[cat[inst[a["instance_token"]]["category_token"]]["name"].split(".")[-1] for a in anns]))
print(f"已发送 {len(key)} 个文件到 Rerun。拖动底部时间轴，看相机画面、点云和框是否同步移动。")
