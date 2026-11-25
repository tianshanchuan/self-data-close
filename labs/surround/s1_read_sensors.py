"""阶段 1.1：读三种传感器文件，看清它们在磁盘上的结构。

- 激光雷达 .pcd.bin：纯二进制，每个点 5 个 float32（x, y, z, 强度, 线束号），单位米，传感器坐标系
- 毫米波雷达 .pcd：ASCII 文件头 + 二进制数据，字段由文件头描述
- 相机 .jpg：1600x900

运行：python labs/surround/s1_read_sensors.py
"""
import os

import numpy as np
from PIL import Image

import lab_env as E


def read_lidar(path):
    """读 nuScenes 激光雷达点云，返回 (N, 5) 数组。"""
    return np.fromfile(path, dtype=np.float32).reshape(-1, 5)


def read_radar_pcd(path):
    """读毫米波雷达 .pcd：先逐行解析 ASCII 头，读到 DATA 行后按 FIELDS/SIZE/TYPE 组装结构化 dtype。"""
    tmap = {("F", 4): "f4", ("F", 8): "f8", ("I", 1): "i1", ("I", 2): "i2", ("I", 4): "i4",
            ("U", 1): "u1", ("U", 2): "u2", ("U", 4): "u4"}
    header = {}
    with open(path, "rb") as f:
        while True:
            k, *v = f.readline().decode("ascii").strip().split()
            header[k] = v
            if k == "DATA":
                break
        dt = np.dtype([(n, tmap[(t, int(s))]) for n, s, t in zip(header["FIELDS"], header["SIZE"], header["TYPE"])])
        n = int(header["POINTS"][0])
        data = np.frombuffer(f.read(n * dt.itemsize), dtype=dt, count=n)
    return header, data


# 每个通道取第一个关键帧文件
ch = E.calib_channel()
first = {}
for sd in E.table("sample_data"):
    if sd["is_key_frame"]:
        first.setdefault(ch[sd["calibrated_sensor_token"]][0], sd)

# 激光雷达
p = os.path.join(E.NU_ROOT, first["LIDAR_TOP"]["filename"])
pts = read_lidar(p)
print(f"[LIDAR_TOP] {os.path.basename(p)}  {os.path.getsize(p)/1e6:.2f} MB  点数 {len(pts)}")
print(f"  x 范围 {pts[:,0].min():.1f}~{pts[:,0].max():.1f} m · y {pts[:,1].min():.1f}~{pts[:,1].max():.1f} m · z {pts[:,2].min():.1f}~{pts[:,2].max():.1f} m")
print(f"  强度 均值 {pts[:,3].mean():.1f}，线束号 {int(pts[:,4].min())}~{int(pts[:,4].max())}（32 线）")
print(f"  距离 >50m 的点占 {(np.linalg.norm(pts[:,:2],axis=1)>50).mean():.1%}")

# 毫米波雷达
p = os.path.join(E.NU_ROOT, first["RADAR_FRONT"]["filename"])
hdr, rad = read_radar_pcd(p)
print(f"\n[RADAR_FRONT] {os.path.basename(p)}  点数 {len(rad)}")
print(f"  字段：{', '.join(hdr['FIELDS'])}")
print(f"  前 3 个点的 x/y/径向速度 vx_comp：{[(round(float(r['x']),1), round(float(r['y']),1), round(float(r['vx_comp']),2)) for r in rad[:3]]}")

# 相机
for cam in E.CAMS:
    p = os.path.join(E.NU_ROOT, first[cam]["filename"])
    im = Image.open(p)
    print(f"[{cam:16s}] {im.size} {im.mode}  {os.path.getsize(p)/1e3:.0f} KB")

# 规模统计：关键帧 vs sweeps
df = E.sample_data_flat()
g = df.groupby(["modality", "is_key_frame"]).size().unstack(fill_value=0)
print("\n文件数（False=sweeps 非关键帧，True=关键帧）：")
print(g)
