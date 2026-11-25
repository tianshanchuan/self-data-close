#!/usr/bin/env python3
"""环视阶段 8：自车轨迹抽取 + 开环规划基线。

从 nuScenes mini 每条场景的自车位姿序列，抽取"未来 N 秒轨迹"，用一个零依赖的恒速度基线
（constant-velocity：按当前速度方向外推）预测未来轨迹，和真值轨迹比开环指标：
- ADE（平均位移误差）、FDE（最终位移误差）
这是端到端规划的开环评测雏形，不做仿真闭环。纯元数据、本机秒级完成。
"""
import argparse
import json
import math
import os
import time

from _common import write_json_atomic  # noqa: E402


def load_table(root, name):
    return json.load(open(os.path.join(root, name + ".json"), encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nuscenes-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--horizon-s", type=float, default=3.0, help="预测时域（秒）")
    args = ap.parse_args()
    t0 = time.time()

    meta = os.path.join(args.nuscenes_dir, "v1.0-mini")
    if not os.path.isdir(meta):
        meta = args.nuscenes_dir
    scenes = load_table(meta, "scene")
    samples = load_table(meta, "sample")
    sdata = load_table(meta, "sample_data")
    ego = {e["token"]: e for e in load_table(meta, "ego_pose")}
    calib = {c["token"]: c for c in load_table(meta, "calibrated_sensor")}
    sensor = {s["token"]: s for s in load_table(meta, "sensor")}

    lidar_cs = {c["token"] for c in calib.values() if (sensor.get(c["sensor_token"]) or {}).get("channel") == "LIDAR_TOP"}
    ego_of_sample = {}
    for sd in sdata:
        if sd.get("is_key_frame") and sd["calibrated_sensor_token"] in lidar_cs:
            e = ego.get(sd["ego_pose_token"])
            if e:
                ego_of_sample[sd["sample_token"]] = (sd["timestamp"], e["translation"][:2])

    by_scene = {}
    s_by_token = {s["token"]: s for s in samples}
    for s in samples:
        by_scene.setdefault(s["scene_token"], []).append(s)
    for lst in by_scene.values():
        lst.sort(key=lambda s: s["timestamp"])

    ades, fdes, n_cases = [], [], 0
    per_scene = []
    for sc in scenes:
        seq = [ego_of_sample[s["token"]] for s in by_scene.get(sc["token"], []) if s["token"] in ego_of_sample]
        if len(seq) < 4:
            continue
        s_ade, s_fde, s_n = [], [], 0
        for i in range(1, len(seq) - 1):
            t_now, p_now = seq[i]
            t_prev, p_prev = seq[i - 1]
            dt0 = max(1e-3, (t_now - t_prev) / 1e6)
            vx = (p_now[0] - p_prev[0]) / dt0
            vy = (p_now[1] - p_prev[1]) / dt0
            fut = [(t, p) for (t, p) in seq[i + 1:] if (t - t_now) / 1e6 <= args.horizon_s]
            if not fut:
                continue
            errs = []
            for (t, p) in fut:
                h = (t - t_now) / 1e6
                pred = (p_now[0] + vx * h, p_now[1] + vy * h)
                errs.append(math.dist(pred, p))
            s_ade.append(sum(errs) / len(errs))
            s_fde.append(errs[-1])
            s_n += 1
        if s_n:
            ades += s_ade
            fdes += s_fde
            n_cases += s_n
            per_scene.append({"scene": sc.get("name", sc["token"][:8]), "cases": s_n,
                              "ade": round(sum(s_ade) / len(s_ade), 3), "fde": round(sum(s_fde) / len(s_fde), 3)})

    report = {
        "task": "自车轨迹开环规划基线（恒速度外推）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "horizon_s": args.horizon_s,
        "cases": n_cases,
        "baseline": "constant_velocity",
        "ADE": round(sum(ades) / len(ades), 3) if ades else None,
        "FDE": round(sum(fdes) / len(fdes), 3) if fdes else None,
        "per_scene": per_scene,
        "note": "开环指标：ADE/FDE 越小越好。恒速度是最弱基线，供后续学习式规划器对比。",
        "cost": {"elapsedMs": int((time.time() - t0) * 1000)},
    }
    os.makedirs(args.out, exist_ok=True)
    write_json_atomic(os.path.join(args.out, "planning_openloop.json"), report)
    print(f"开环规划基线（恒速度，时域 {args.horizon_s}s）：{n_cases} 例 · ADE={report['ADE']}m · FDE={report['FDE']}m")


if __name__ == "__main__":
    main()
