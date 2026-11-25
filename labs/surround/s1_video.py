"""阶段 1.2：用 sweeps 的连续帧合成视频，再按 2Hz 抽帧，看"恒定帧率视频"会丢掉真实时间戳。

步骤：
1. 取一个场景某路相机的全部帧（关键帧 + sweeps），按时间戳排序，软链接成 frame_00000.jpg ...
2. ffmpeg 按 12fps 合成 MP4（恒定帧率：第 i 帧的视频时间 = i/12 秒）
3. PyAV 解码，每 0.5s 取一帧，用帧序号反查原始时间戳，和最近关键帧比时间差

结论：原始帧间隔并不严格是 1/12 秒，CFR 视频会让"视频时间"和"真实采集时间"逐渐偏离，
所以工程上抽帧必须保留原始时间戳的旁路文件（sidecar），不能只靠视频里的时间。

运行：python labs/surround/s1_video.py --scene scene-0061 --channel CAM_FRONT
"""
import argparse
import os
import subprocess

import av
import numpy as np

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--scene", default="scene-0061")
ap.add_argument("--channel", default="CAM_FRONT")
ap.add_argument("--fps", type=int, default=12, help="合成视频的恒定帧率（相机原始约 12Hz）")
args = ap.parse_args()

df = E.sample_data_flat()
frames = df[(df.scene == args.scene) & (df.channel == args.channel)].sort_values("timestamp").reset_index(drop=True)
if frames.empty:
    raise SystemExit(f"没有找到 {args.scene}/{args.channel}，可选场景：{sorted(df.scene.dropna().unique())}")
work = os.path.join(E.OUT, "video", f"{args.scene}_{args.channel}")
os.makedirs(work, exist_ok=True)
for i, fn in enumerate(frames.filename):  # 软链接成连续编号，ffmpeg 才能按序读
    dst = os.path.join(work, f"frame_{i:05d}.jpg")
    if os.path.lexists(dst):
        os.remove(dst)
    os.symlink(os.path.join(E.NU_ROOT, fn), dst)
iv = np.diff(frames.timestamp.values) / 1000.0
print(f"{len(frames)} 帧（关键帧 {int(frames.is_key_frame.sum())}），原始帧间隔 ms：中位 {np.median(iv):.1f} · p5 {np.percentile(iv,5):.1f} · p95 {np.percentile(iv,95):.1f}")

mp4 = os.path.join(E.OUT, "video", f"{args.scene}_{args.channel}.mp4")
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(args.fps), "-i", os.path.join(work, "frame_%05d.jpg"),
                "-c:v", "libx264", "-pix_fmt", "yuv420p", mp4], check=True)
print(f"视频：{mp4}  {os.path.getsize(mp4)/1e6:.1f} MB（原图合计 {sum(os.path.getsize(os.path.join(E.NU_ROOT,f)) for f in frames.filename)/1e6:.1f} MB）")

# 按 2Hz 抽帧：用"视频时间 × 帧率"反推帧序号，再查原始时间戳
key_ts = frames[frames.is_key_frame].timestamp.values
container = av.open(mp4)
stream = container.streams.video[0]
errs, next_t = [], 0.0
t0 = frames.timestamp.iloc[0]
for frame in container.decode(stream):
    t = float(frame.pts * stream.time_base)
    if t + 1e-6 < next_t:
        continue
    next_t += 0.5
    idx = int(round(t * args.fps))
    video_real_ts = t0 + t * 1e6                     # 假设视频时间 = 真实时间
    true_ts = frames.timestamp.iloc[idx]             # 该帧真实采集时间
    nearest_key = key_ts[np.argmin(np.abs(key_ts - true_ts))]
    errs.append(((video_real_ts - true_ts) / 1000, (true_ts - nearest_key) / 1000))
container.close()
e = np.array(errs)
print(f"抽出 {len(e)} 帧：视频时间与真实时间的偏差 ms，开头 {e[0,0]:.0f} → 结尾 {e[-1,0]:.0f}")
print(f"抽出帧与最近关键帧的时间差 ms：中位 {np.median(np.abs(e[:,1])):.0f}，最大 {np.abs(e[:,1]).max():.0f}")
