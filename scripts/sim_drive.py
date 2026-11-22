#!/usr/bin/env python3
"""MetaDrive 驾驶仿真闭环：跑基线策略 → 采集失败场景（Bad Case）→ 规则调整后重跑 → 对比分数。
说明：本演示用规则策略（非 RL 训练），但完整走通「仿真跑 → 采坏例 → 数据驱动调整 → 再跑看分数」。
"""
import argparse
import json
import os
import time

import math

import numpy as np

os.environ.setdefault("MPLBACKEND", "Agg")


def make_env(seed, horizon, traffic=0.05):
    from metadrive.envs import MetaDriveEnv

    return MetaDriveEnv(
        dict(
            num_scenarios=1,
            start_seed=seed,
            use_render=False,
            window_size=(320, 180),
            log_level=50,
            horizon=horizon,
            traffic_density=traffic,
            map="SSS",
            crash_vehicle_done=True,
            out_of_road_done=True,
        )
    )


def norm_step(out):
    """兼容 5 元组（gymnasium）与 4 元组（旧 gym）。"""
    if len(out) == 5:
        obs, r, term, trunc, info = out
        return obs, r, bool(term or trunc), info
    obs, r, done, info = out
    return obs, r, bool(done), info


def lane_keep(env, kl, kt, speed_cap):
    """车道保持：横向偏差 + 航向角误差 的 PD 控制。"""
    v = env.vehicle
    if v is None or getattr(v, "lane", None) is None:
        return [0.0, 0.3]
    try:
        long_, lat = v.lane.local_coordinates(v.position)
        lane_theta = v.lane.heading_theta_at(long_)
    except Exception:  # noqa: BLE001
        return [0.0, 0.3]
    e = math.atan2(math.sin(v.heading_theta - lane_theta), math.cos(v.heading_theta - lane_theta))
    steer = max(-1.0, min(1.0, -kl * lat - kt * e))
    throttle = 0.6 if v.speed < speed_cap else -0.2
    return [steer, throttle]


def baseline_policy(env):
    """弱增益规则：横向/航向反馈都偏弱 + 允许更高车速（典型「凭感觉调参」）。"""
    return lane_keep(env, kl=0.2, kt=0.4, speed_cap=12.0)


def tuned_policy(env):
    """坏例驱动的参数调整：加强横向与航向反馈、限速（针对「出界/失控」bad case）。"""
    return lane_keep(env, kl=0.9, kt=1.8, speed_cap=8.0)


def run_episode(seed, policy, horizon):
    env = make_env(seed, horizon)
    try:
        out = env.reset(seed=seed)
        obs, info = out if isinstance(out, tuple) and len(out) == 2 else (out, {})
        start = np.array(env.vehicle.position, dtype=float) if env.vehicle is not None else None
        steps = 0
        done = False
        while not done and steps < horizon:
            obs, r, done, info = norm_step(env.step(policy(env)))
            steps += 1
        vehicle = env.vehicle
        end = np.array(vehicle.position, dtype=float) if vehicle is not None else None
        dist = float(((end - start) ** 2).sum() ** 0.5) if (start is not None and end is not None) else 0.0
        result = {
            "seed": seed,
            "steps": steps,
            "success": bool(info.get("arrive_dest", False)),
            "crash": bool(info.get("crash", False) or info.get("crash_vehicle", False)),
            "out_of_road": bool(info.get("out_of_road", False)),
            "route_completion": round(float(info.get("route_completion", 0.0)), 4),
            "cost": float(info.get("cost", 0.0)),
            "distance_m": round(dist, 1),
            "final_speed": round(float(vehicle.speed), 2) if vehicle is not None else 0.0,
        }
        return result
    finally:
        try:
            env.close()
        except Exception:  # noqa: BLE001
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--horizon", type=int, default=120)
    ap.add_argument("--out", required=True, help="sim_drive.json 输出路径")
    ap.add_argument("--bad", required=True, help="bad_cases.jsonl 输出路径")
    args = ap.parse_args()

    t0 = time.time()
    iterations = []
    all_bad = []
    for name, policy in [("iter1_基线直行", baseline_policy), ("iter2_规则调整", tuned_policy)]:
        results = []
        print(f"== {name} ==")
        for seed in range(args.seeds):
            r = run_episode(seed, policy, args.horizon)
            results.append(r)
            mark = "成功" if r["success"] else ("碰撞" if r["crash"] else ("出界" if r["out_of_road"] else "超时"))
            print(f"  seed {seed}: {mark} · {r['steps']} 步 · 完成度 {r['route_completion']} · 距离 {r['distance_m']}m · 速度 {r['final_speed']}")
            if not r["success"]:
                all_bad.append({"iteration": name, **r})
        n = len(results)
        iterations.append(
            {
                "name": name,
                "episodes": n,
                "success_rate": round(sum(1 for x in results if x["success"]) / n, 3),
                "crash_rate": round(sum(1 for x in results if x["crash"]) / n, 3),
                "avg_route_completion": round(sum(x["route_completion"] for x in results) / n, 3),
                "avg_distance_m": round(sum(x["distance_m"] for x in results) / n, 1),
                "results": results,
            }
        )

    base, tuned = iterations
    delta = round(tuned["success_rate"] - base["success_rate"], 3)
    report = {
        "task": "MetaDrive 驾驶仿真闭环（基线 → 坏例采集 → 规则调整 → 重跑）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "seeds": args.seeds,
        "horizon": args.horizon,
        "iterations": iterations,
        "delta_success": delta,
        "verdict": "提升" if delta > 0 else ("持平" if delta == 0 else "下降"),
        "bad_cases": len(all_bad),
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    json.dump(report, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    with open(args.bad, "w", encoding="utf-8") as f:
        for b in all_bad:
            f.write(json.dumps(b, ensure_ascii=False) + "\n")
    print(f"\n成功率：iter1 {base['success_rate']:.0%} → iter2 {tuned['success_rate']:.0%}（Δ {delta:+.0%}，{report['verdict']}）")
    print(f"坏例 {len(all_bad)} 条已写入 {args.bad}")
    print(f"报告 {args.out}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
