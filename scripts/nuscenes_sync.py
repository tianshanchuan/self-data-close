#!/usr/bin/env python3
"""环视阶段 1–2：多传感器关键帧对齐 + 质量门禁依据。

从 nuScenes v1.0-mini 读取每个关键帧（sample）的 6 路相机、LIDAR_TOP、自车位姿与标定，
按关键帧对齐成一张「多传感器清单」，并计算质量指标：相机齐全性、相机与激光雷达的时间差、
标定缺失、自车位姿跳变。输出：
- frames.parquet：逐关键帧一行（scene / sample / 时间戳 / 6 路相机 + LIDAR 路径 / 相机-LIDAR 最大时间差 ms / 位姿）
- sync_report.json：统计与质量门禁依据（供 dbt / 场景切片使用）
数据体积很小（mini 约 400 关键帧），纯元数据处理，不复制图像。
"""
import argparse
import json
import math
import os
import time

from _common import write_json_atomic  # noqa: E402

CAMS = ["CAM_FRONT", "CAM_FRONT_RIGHT", "CAM_BACK_RIGHT", "CAM_BACK", "CAM_BACK_LEFT", "CAM_FRONT_LEFT"]


def load_table(root, name):
    return json.load(open(os.path.join(root, name + ".json"), encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nuscenes-dir", required=True, help="nuScenes v1.0-mini 根目录（含 v1.0-mini/ 与 samples/）")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--max-cam-lidar-ms", type=float, default=55.0, help="相机-LIDAR 时间差门限（毫秒）：超过记为失步")
    ap.add_argument("--max-ego-jump-m", type=float, default=5.0, help="相邻关键帧自车位移门限（米）：超过记为位姿跳变")
    args = ap.parse_args()
    t0 = time.time()

    meta = os.path.join(args.nuscenes_dir, "v1.0-mini")
    if not os.path.isdir(meta):
        meta = args.nuscenes_dir
    need = ["sample", "sample_data", "ego_pose", "calibrated_sensor", "sensor", "scene"]
    for n in need:
        if not os.path.isfile(os.path.join(meta, n + ".json")):
            print(f"缺少 nuScenes 元数据：{os.path.join(meta, n + '.json')}（先运行「nuScenes mini 入库」）")
            raise SystemExit(2)

    sample = load_table(meta, "sample")
    sdata = load_table(meta, "sample_data")
    ego = {e["token"]: e for e in load_table(meta, "ego_pose")}
    calib = {c["token"]: c for c in load_table(meta, "calibrated_sensor")}
    sensor = {s["token"]: s for s in load_table(meta, "sensor")}
    scenes = {s["token"]: s for s in load_table(meta, "scene")}

    chan_of = {}  # calibrated_sensor_token -> channel
    for cs in calib.values():
        sen = sensor.get(cs["sensor_token"])
        if sen:
            chan_of[cs["token"]] = sen["channel"]

    # 每个 sample 的关键帧 sample_data（is_key_frame=True），按通道归类
    by_sample = {}
    for sd in sdata:
        if not sd.get("is_key_frame"):
            continue
        ch = chan_of.get(sd["calibrated_sensor_token"])
        if ch:
            by_sample.setdefault(sd["sample_token"], {})[ch] = sd

    rows = []
    issues = {"missing_camera": 0, "cam_lidar_desync": 0, "missing_calib": 0, "ego_jump": 0}
    prev_xyz_by_scene = {}
    for s in sample:
        chans = by_sample.get(s["token"], {})
        lidar = chans.get("LIDAR_TOP")
        cams_present = [c for c in CAMS if c in chans]
        lidar_ts = lidar["timestamp"] if lidar else None
        cam_lidar_ms = None
        if lidar_ts is not None and cams_present:
            cam_lidar_ms = max(abs(chans[c]["timestamp"] - lidar_ts) / 1000.0 for c in cams_present)
        missing_cam = len(cams_present) < len(CAMS)
        ego_pose = ego.get(lidar["ego_pose_token"]) if lidar else None
        xyz = ego_pose["translation"] if ego_pose else None
        jump = None
        if xyz is not None:
            prev = prev_xyz_by_scene.get(s["scene_token"])
            if prev is not None:
                jump = math.dist(xyz[:2], prev[:2])
            prev_xyz_by_scene[s["scene_token"]] = xyz
        missing_calib = lidar is not None and not ego_pose
        if missing_cam:
            issues["missing_camera"] += 1
        if cam_lidar_ms is not None and cam_lidar_ms > args.max_cam_lidar_ms:
            issues["cam_lidar_desync"] += 1
        if missing_calib:
            issues["missing_calib"] += 1
        if jump is not None and jump > args.max_ego_jump_m:
            issues["ego_jump"] += 1
        rows.append({
            "scene": scenes.get(s["scene_token"], {}).get("name", s["scene_token"][:8]),
            "sample_token": s["token"],
            "timestamp": s["timestamp"],
            "n_cams": len(cams_present),
            "has_lidar": bool(lidar),
            "cam_lidar_ms": round(cam_lidar_ms, 2) if cam_lidar_ms is not None else None,
            "ego_jump_m": round(jump, 3) if jump is not None else None,
            "ego_x": xyz[0] if xyz else None,
            "ego_y": xyz[1] if xyz else None,
        })

    os.makedirs(args.out, exist_ok=True)
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq

        pq.write_table(pa.Table.from_pylist(rows), os.path.join(args.out, "frames.parquet"))
        wrote_parquet = True
    except Exception as e:  # noqa: BLE001
        json.dump(rows, open(os.path.join(args.out, "frames.json"), "w", encoding="utf-8"), ensure_ascii=False)
        wrote_parquet = False
        print(f"parquet 写入失败（{e}），改写 frames.json")

    n = len(rows)
    report = {
        "task": "nuScenes 多传感器关键帧对齐",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "nuscenes_dir": os.path.abspath(args.nuscenes_dir),
        "keyframes": n,
        "scenes": len({r["scene"] for r in rows}),
        "cameras_expected": len(CAMS),
        "issues": issues,
        "thresholds": {"max_cam_lidar_ms": args.max_cam_lidar_ms, "max_ego_jump_m": args.max_ego_jump_m},
        "quality": {
            "full_camera_rate": round(1 - issues["missing_camera"] / n, 4) if n else 0,
            "cam_lidar_sync_rate": round(1 - issues["cam_lidar_desync"] / n, 4) if n else 0,
            "ego_pose_rate": round(1 - issues["missing_calib"] / n, 4) if n else 0,
        },
        "frames_table": "frames.parquet" if wrote_parquet else "frames.json",
        "cost": {"elapsedMs": int((time.time() - t0) * 1000)},
    }
    write_json_atomic(os.path.join(args.out, "sync_report.json"), report)
    print(f"关键帧 {n} · 场景 {report['scenes']} · 6 路相机齐全率 {report['quality']['full_camera_rate']} · "
          f"相机-LIDAR 同步率 {report['quality']['cam_lidar_sync_rate']} · 位姿齐全率 {report['quality']['ego_pose_rate']}")
    for k, v in issues.items():
        if v:
            print(f"  ⚠ {k}: {v}")


if __name__ == "__main__":
    main()
