#!/usr/bin/env python3
"""环视阶段 3：场景切片与标签。

从 nuScenes mini 的场景描述文本与自车运动，给每个关键帧打标签：
- 文本标签：night / rain（来自 scene.description，大小写不敏感关键词）
- 运动标签：turn（偏航角变化大）、stop（近似静止）、accel（速度变化大），否则 straight
- 密度标签：crowd（该帧标注框数 ≥ 阈值）
输出 scene_tags.parquet（逐关键帧标签）与 tags_report.json（各标签计数），供检索与挖掘使用。
"""
import argparse
import json
import math
import os
import time

from _common import write_json_atomic  # noqa: E402


def load_table(root, name):
    return json.load(open(os.path.join(root, name + ".json"), encoding="utf-8"))


def yaw_of(q):
    # 四元数 (w,x,y,z) → 偏航角（绕 z）
    w, x, y, z = q
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nuscenes-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--crowd-min", type=int, default=20, help="每帧标注框数 ≥ 该值记为密集")
    ap.add_argument("--turn-deg", type=float, default=5.0, help="相邻关键帧偏航角变化 ≥ 该值（度）记为转弯")
    ap.add_argument("--stop-mps", type=float, default=0.5, help="速度 < 该值（米/秒）记为停车")
    args = ap.parse_args()
    t0 = time.time()

    meta = os.path.join(args.nuscenes_dir, "v1.0-mini")
    if not os.path.isdir(meta):
        meta = args.nuscenes_dir
    for n in ("sample", "scene", "ego_pose", "sample_data", "sample_annotation", "calibrated_sensor", "sensor"):
        if not os.path.isfile(os.path.join(meta, n + ".json")):
            print(f"缺少 nuScenes 元数据：{n}.json")
            raise SystemExit(2)

    scenes = {s["token"]: s for s in load_table(meta, "scene")}
    samples = load_table(meta, "sample")
    ego = {e["token"]: e for e in load_table(meta, "ego_pose")}
    sdata = load_table(meta, "sample_data")
    anns = load_table(meta, "sample_annotation")
    calib = {c["token"]: c for c in load_table(meta, "calibrated_sensor")}
    sensor = {s["token"]: s for s in load_table(meta, "sensor")}

    lidar_cs = {c["token"] for c in calib.values() if (sensor.get(c["sensor_token"]) or {}).get("channel") == "LIDAR_TOP"}
    ego_of_sample = {}
    for sd in sdata:
        if sd.get("is_key_frame") and sd["calibrated_sensor_token"] in lidar_cs:
            ego_of_sample[sd["sample_token"]] = ego.get(sd["ego_pose_token"])
    ann_count = {}
    for a in anns:
        ann_count[a["sample_token"]] = ann_count.get(a["sample_token"], 0) + 1

    rows = []
    counts = {}
    prev = {}  # scene -> (ts, xyz, yaw)
    for s in samples:
        sc = scenes.get(s["scene_token"], {})
        desc = (sc.get("description") or "").lower()
        tags = []
        if "night" in desc:
            tags.append("night")
        if "rain" in desc:
            tags.append("rain")
        if "intersection" in desc or "turn" in desc:
            tags.append("desc_turn")
        pose = ego_of_sample.get(s["token"])
        motion = "straight"
        if pose:
            xyz = pose["translation"]
            yaw = yaw_of(pose["rotation"])
            p = prev.get(s["scene_token"])
            if p:
                dt = max(1e-3, (s["timestamp"] - p[0]) / 1e6)
                dist = math.dist(xyz[:2], p[1][:2])
                speed = dist / dt
                dyaw = abs(math.degrees((yaw - p[2] + math.pi) % (2 * math.pi) - math.pi))
                if speed < args.stop_mps:
                    motion = "stop"
                elif dyaw >= args.turn_deg:
                    motion = "turn"
            prev[s["scene_token"]] = (s["timestamp"], xyz, yaw)
        tags.append(f"motion_{motion}")
        nbox = ann_count.get(s["token"], 0)
        if nbox >= args.crowd_min:
            tags.append("crowd")
        for tg in tags:
            counts[tg] = counts.get(tg, 0) + 1
        rows.append({"scene": sc.get("name", s["scene_token"][:8]), "sample_token": s["token"],
                     "timestamp": s["timestamp"], "tags": ",".join(tags), "n_box": nbox})

    os.makedirs(args.out, exist_ok=True)
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq

        pq.write_table(pa.Table.from_pylist(rows), os.path.join(args.out, "scene_tags.parquet"))
        table = "scene_tags.parquet"
    except Exception:  # noqa: BLE001
        json.dump(rows, open(os.path.join(args.out, "scene_tags.json"), "w", encoding="utf-8"), ensure_ascii=False)
        table = "scene_tags.json"

    report = {
        "task": "nuScenes 场景切片与标签",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "keyframes": len(rows),
        "tag_counts": dict(sorted(counts.items(), key=lambda x: -x[1])),
        "tags_table": table,
        "thresholds": {"crowd_min": args.crowd_min, "turn_deg": args.turn_deg, "stop_mps": args.stop_mps},
        "cost": {"elapsedMs": int((time.time() - t0) * 1000)},
    }
    write_json_atomic(os.path.join(args.out, "tags_report.json"), report)
    print(f"关键帧 {len(rows)} · 标签分布：" + "，".join(f"{k}={v}" for k, v in report["tag_counts"].items()))


if __name__ == "__main__":
    main()
