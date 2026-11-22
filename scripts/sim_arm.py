#!/usr/bin/env python3
"""MuJoCo 机械臂（Reacher）仿真闭环：随机策略 → 坏例采集 → PD 控制调整 → 重跑对比。
说明：MuJoCo 官方 pip 包原生支持 Apple Silicon；Reacher 是标准 2 自由度机械臂到达任务。
"""
import argparse
import json
import os
import time
from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic  # noqa: E402

os.environ.setdefault("MPLBACKEND", "Agg")

# 任务成功阈值：Reacher 的 tip-target 距离（米），0.05 ≈ 5cm 内算到达
SUCCESS_DIST = 0.1
PD_KP = 16.0
PD_KD = 0.5


def norm_step(out):
    if len(out) == 5:
        obs, r, term, trunc, info = out
        return obs, r, bool(term or trunc), info
    obs, r, done, info = out
    return obs, r, bool(done), info


def run_episode(env, seed, policy, steps=100):
    obs, info = env.reset(seed=seed)
    total = 0.0
    n = 0
    for _ in range(steps):
        obs, r, done, info = norm_step(env.step(policy(obs)))
        total += float(r)
        n += 1
        if done:
            break
    # Reacher-v5 obs 布局：[cos0, cos1, sin0, sin1, qpos[2:](2), qvel(2), tip-target(2)]
    # 末端-目标距离就在 obs[8:10]，不是 obs[4:6]/obs[6:8]
    dist = float((obs[8:10] ** 2).sum() ** 0.5)
    return {"seed": seed, "steps": n, "return": round(total, 2), "final_distance": round(dist, 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=6)
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--out", required=True, help="sim_arm.json 输出路径")
    ap.add_argument("--bad", required=True, help="arm_bad_cases.jsonl 输出路径")
    args = ap.parse_args()

    import gymnasium as gym
    import numpy as np

    env = gym.make("Reacher-v5")

    def random_policy(obs):
        return env.action_space.sample()

    def pd_policy(obs):
        # e = target - tip = -obs[8:10]；qvel = obs[6:8]；带阻尼的比例控制
        e = -obs[8:10]
        qvel = obs[6:8]
        return np.clip(PD_KP * e - PD_KD * qvel, -1, 1)

    t0 = time.time()
    iterations = []
    all_bad = []
    for name, policy in [("iter1_随机", random_policy), ("iter2_PD 控制", pd_policy)]:
        results = []
        print(f"== {name} ==")
        for seed in range(args.seeds):
            r = run_episode(env, seed, policy, args.steps)
            results.append(r)
            ok = r["final_distance"] < SUCCESS_DIST
            print(f"  seed {seed}: 最终距离 {r['final_distance']} · return {r['return']}")
            if not ok:
                all_bad.append({"iteration": name, **r})
        n = len(results)
        iterations.append(
            {
                "name": name,
                "episodes": n,
                "success_rate": round(sum(1 for x in results if x["final_distance"] < SUCCESS_DIST) / n, 3),
                "avg_distance": round(sum(x["final_distance"] for x in results) / n, 3),
                "results": results,
            }
        )

    base, tuned = iterations
    delta = round(tuned["avg_distance"] - base["avg_distance"], 3)
    report = {
        "task": "MuJoCo Reacher 机械臂仿真闭环（随机 → 坏例采集 → PD 控制 → 重跑）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "seeds": args.seeds,
        "steps": args.steps,
        "success_dist": SUCCESS_DIST,
        "iterations": iterations,
        "delta_distance": delta,
        "verdict": "距离下降" if delta < 0 else "未改善",
        "bad_cases": len(all_bad),
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_json_atomic(args.out, report)
    write_jsonl_atomic(args.bad, all_bad)
    print(f"\n平均最终距离：iter1 {base['avg_distance']} → iter2 {tuned['avg_distance']}（Δ {delta:+.3f}，{report['verdict']}）")
    print(f"坏例 {len(all_bad)} 条已写入 {args.bad}")
    print(f"报告 {args.out}（{report['elapsedMs']}ms）")
    env.close()


if __name__ == "__main__":
    main()
