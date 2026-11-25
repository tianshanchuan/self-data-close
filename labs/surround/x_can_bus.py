"""延展 B：nuScenes CAN bus 高频车辆信号 → 重采样对齐到关键帧 → 识别急刹 / 急转事件。

前置：nuScenes 官网下载 "CAN bus expansion"（can_bus.zip），解压到 NU_ROOT/can_bus/
     文件形如 scene-0061_vehicle_monitor.json（约 2Hz：车速、方向盘转角、油门、刹车）
             scene-0061_pose.json（约 50Hz：速度、加速度、角速度）
运行：python labs/surround/x_can_bus.py --brake-decel 3.0 --steer-rate 60
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--can-dir", default=os.path.join(E.NU_ROOT, "can_bus"))
ap.add_argument("--brake-decel", type=float, default=3.0, help="纵向减速度 ≥ 该值（m/s²）记为急刹")
ap.add_argument("--steer-rate", type=float, default=60.0, help="方向盘转角变化率 ≥ 该值（度/秒）记为急转")
args = ap.parse_args()
if not os.path.isdir(args.can_dir):
    raise SystemExit(f"没找到 {args.can_dir}：先从 nuScenes 官网下载 CAN bus expansion 并解压")

mini_scenes = {s["name"] for s in E.table("scene")}
sig_rows, events = [], []
for sc in sorted(mini_scenes):
    vm_p = os.path.join(args.can_dir, f"{sc}_vehicle_monitor.json")
    pose_p = os.path.join(args.can_dir, f"{sc}_pose.json")
    if not (os.path.isfile(vm_p) and os.path.isfile(pose_p)):
        print(f"跳过 {sc}（没有 CAN 数据，nuScenes 少数场景本来就缺）")
        continue
    vm = pd.DataFrame(json.load(open(vm_p)))          # utime, vehicle_speed(km/h), steering(deg), brake, throttle ...
    pose = pd.DataFrame(json.load(open(pose_p)))      # utime, accel[3], vel[3], rotation_rate[3]
    pose["ax"] = pose.accel.map(lambda a: a[0])        # 纵向加速度
    # 1) 统一到 10Hz 时间网格：高频的取均值，低频的线性插值
    t = pd.to_datetime(pose.utime, unit="us")
    p10 = pose.assign(t=t).set_index("t")[["ax"]].resample("100ms").mean()
    v = vm.assign(t=pd.to_datetime(vm.utime, unit="us")).set_index("t")[["vehicle_speed", "steering", "brake"]]
    v10 = v.resample("100ms").mean().interpolate(limit=20)
    g = p10.join(v10, how="inner").dropna(subset=["ax", "vehicle_speed"])
    g["steer_rate"] = g.steering.diff().abs() / 0.1
    g["scene"] = sc
    # 2) 事件：连续 ≥ 3 个点超阈值才算（去抖）
    for name, cond in (("hard_brake", g.ax <= -args.brake_decel), ("sharp_steer", g.steer_rate >= args.steer_rate)):
        run = (cond != cond.shift()).cumsum()
        for _, seg in g[cond].groupby(run[cond]):
            if len(seg) >= 3:
                events.append({"scene": sc, "event": name, "start": seg.index[0], "end": seg.index[-1],
                               "peak": float(seg.ax.min() if name == "hard_brake" else seg.steer_rate.max())})
    sig_rows.append(g.reset_index())

sig = pd.concat(sig_rows) if sig_rows else pd.DataFrame()
ev = pd.DataFrame(events)
print(f"信号：{len(sig)} 行（10Hz），事件：{len(ev)} 个")
if len(ev):
    print(ev.groupby("event").size().to_string())
    print(ev.head(10).to_string(index=False))
# 3) 和阶段 3 的位姿标签对比：位姿说"直行"但 CAN 检测到急转的片段，就是标签需要修正的地方
wide_p = os.path.join(E.OUT, "scene", "scene_tag_wide.parquet")
if len(ev) and os.path.isfile(wide_p):
    wide = pd.read_parquet(wide_p)
    st = ev[ev.event == "sharp_steer"].scene.unique()
    mismatch = wide[(wide.scene.isin(st)) & (wide.motion == "straight")]
    print(f"\n位姿标签为 straight、但所在场景有急转事件的片段：{len(mismatch)} 个（逐个核对时间段）")
if len(sig):
    sig["t"] = sig["t"].astype("int64") // 1000
    E.to_iceberg(sig.rename(columns={"t": "utime"}), "raw.can_signal_10hz", ["scene"])
if len(ev):
    ev["start"], ev["end"] = ev.start.astype("int64") // 1000, ev.end.astype("int64") // 1000
    E.to_iceberg(ev, "dws.can_events", ["event"])
