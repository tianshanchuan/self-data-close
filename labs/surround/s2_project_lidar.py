"""阶段 2.1：把激光雷达点云投影到 6 路相机图像上，按距离上色叠加——这是检查标定最常用的方法。

坐标链（两个传感器采样时刻不同，车在动，所以必须经过世界坐标系）：
  激光雷达坐标系 --(lidar 外参)--> 车身@激光雷达时刻 --(ego 位姿)--> 世界
  世界 --(ego 位姿逆)--> 车身@相机时刻 --(相机外参逆)--> 相机坐标系 --(内参 K)--> 像素

判断：点云边缘贴合物体（车身、杆子、路沿）= 标定正常；整体错位 = 外参有问题；
      只有运动物体错位 = 时间同步有问题。

运行：python labs/surround/s2_project_lidar.py --sample 0
      NU_META=labs/surround/out/meta_bad python labs/surround/s2_project_lidar.py --sample 0 --tag bad
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
plt.rcParams["font.sans-serif"] = ["PingFang SC", "Arial Unicode MS", "Heiti SC", "DejaVu Sans"]  # 中文标题不显示成方框
plt.rcParams["axes.unicode_minus"] = False
import numpy as np
from PIL import Image

import lab_env as E


def transform(R, t):
    """旋转矩阵 + 平移 -> 4x4 齐次变换矩阵。"""
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = t
    return T


def pose_T(rec):
    """calibrated_sensor 或 ego_pose 记录 -> 4x4 矩阵（含义：把该坐标系下的点变换到上一级坐标系）。"""
    return transform(E.quat_to_R(rec["rotation"]), np.array(rec["translation"]))


def project(lidar_sd, cam_sd, pts):
    """把激光雷达点 (N,3) 投到相机像素，返回 (uv, depth, 在图内的掩码)。"""
    cs, ego = E.index("calibrated_sensor"), E.index("ego_pose")
    T_lidar2ego = pose_T(cs[lidar_sd["calibrated_sensor_token"]])
    T_ego2global_l = pose_T(ego[lidar_sd["ego_pose_token"]])
    T_ego2global_c = pose_T(ego[cam_sd["ego_pose_token"]])
    T_cam2ego = pose_T(cs[cam_sd["calibrated_sensor_token"]])
    # 一条矩阵链把激光雷达点直接变到相机坐标系
    T = np.linalg.inv(T_cam2ego) @ np.linalg.inv(T_ego2global_c) @ T_ego2global_l @ T_lidar2ego
    P = np.c_[pts, np.ones(len(pts))] @ T.T                      # (N,4)
    depth = P[:, 2]
    K = np.array(cs[cam_sd["calibrated_sensor_token"]]["camera_intrinsic"])
    uvw = P[:, :3] @ K.T
    uv = uvw[:, :2] / np.maximum(uvw[:, 2:3], 1e-6)
    W, H = cam_sd.get("width", 1600), cam_sd.get("height", 900)
    m = (depth > 1.0) & (uv[:, 0] >= 0) & (uv[:, 0] < W) & (uv[:, 1] >= 0) & (uv[:, 1] < H)
    return uv, depth, m


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=0, help="第几个关键帧（按时间排序）")
    ap.add_argument("--tag", default="ok", help="输出文件名后缀，比如 ok / bad")
    args = ap.parse_args()

    sample = sorted(E.table("sample"), key=lambda s: s["timestamp"])[args.sample]
    ch = E.calib_channel()
    sds = {ch[sd["calibrated_sensor_token"]][0]: sd for sd in E.table("sample_data")
           if sd["sample_token"] == sample["token"] and sd["is_key_frame"]}
    lidar = sds["LIDAR_TOP"]
    pts = np.fromfile(os.path.join(E.NU_ROOT, lidar["filename"]), dtype=np.float32).reshape(-1, 5)[:, :3]

    fig, axes = plt.subplots(2, 3, figsize=(24, 9))
    for ax, cam in zip(axes.flat, E.CAMS):
        sd = sds[cam]
        uv, d, m = project(lidar, sd, pts)
        ax.imshow(Image.open(os.path.join(E.NU_ROOT, sd["filename"])))
        ax.scatter(uv[m, 0], uv[m, 1], c=np.clip(d[m], 0, 50), s=1.5, cmap="turbo", alpha=0.8)
        dt = (sd["timestamp"] - lidar["timestamp"]) / 1000
        ax.set_title(f"{cam}  投影点 {int(m.sum())}  相机-雷达 {dt:+.1f} ms", fontsize=10)
        ax.axis("off")
    plt.tight_layout()
    out = os.path.join(E.OUT, f"proj_sample{args.sample}_{args.tag}.jpg")
    plt.savefig(out, dpi=80)
    print(f"已保存 {out}")
