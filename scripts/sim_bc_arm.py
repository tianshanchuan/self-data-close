#!/usr/bin/env python3
"""Mechanical arm behavior cloning loop (MuJoCo Reacher):
expert (PD) demos -> train small BC network -> evaluate -> add demos for failures -> retrain -> compare.

Runs on CPU or Apple MPS; no GPU required.
"""
import argparse
import json
import os
import time
from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic  # noqa: E402

os.environ.setdefault("MPLBACKEND", "Agg")

SUCCESS_DIST = 0.1


def expert_action(obs):
    import numpy as np

    # Reacher-v5 的 tip-target 向量在 obs[8:10]；e = target - tip = -obs[8:10]
    # 专家 = 带阻尼的比例控制（qvel 在 obs[6:8]）
    e = -obs[8:10]
    qvel = obs[6:8]
    return np.clip(16.0 * e - 0.5 * qvel, -1, 1)


def make_env():
    import gymnasium as gym

    return gym.make("Reacher-v5")


def rollout(env, seed, policy, steps=100):
    """用策略走一条轨迹（用于评测）。"""
    obs, info = env.reset(seed=seed)
    traj = []
    done = False
    for _ in range(steps):
        a = policy(obs)
        traj.append((list(map(float, obs)), list(map(float, a))))
        obs, r, term, trunc, info = env.step(a)
        if term or trunc:
            break
    # tip-target 距离在 obs[8:10]
    dist = float((obs[8:10] ** 2).sum() ** 0.5)
    return {"seed": seed, "traj": traj, "final_distance": round(dist, 3), "steps": len(traj)}


def dagger_states(env, seed, policy, steps=100):
    """真正的 DAgger：用策略自己的状态分布，打上专家动作标签（不是只补 reset 轨迹）。"""
    obs, info = env.reset(seed=seed)
    states = []
    for _ in range(steps):
        a = policy(obs)
        states.append((list(map(float, obs)), list(map(float, expert_action(obs)))))
        obs, r, term, trunc, info = env.step(a)
        if term or trunc:
            break
    return states


def train_bc(demos, epochs=300, device="cpu"):
    import numpy as np
    import torch
    import torch.nn as nn

    torch.manual_seed(0)
    x = np.stack([t[0] for ep in demos for t in ep["traj"]]).astype(np.float32)
    y = np.stack([t[1] for ep in demos for t in ep["traj"]]).astype(np.float32)
    mu, sd = x.mean(0), x.std(0) + 1e-6
    net = nn.Sequential(
        nn.Linear(10, 256), nn.Tanh(),
        nn.Linear(256, 256), nn.Tanh(),
        nn.Linear(256, 2), nn.Tanh(),
    ).to(device)
    opt = torch.optim.Adam(net.parameters(), lr=1e-3)
    xs = torch.tensor((x - mu) / sd, dtype=torch.float32, device=device)
    ys = torch.tensor(y, dtype=torch.float32, device=device)
    for _ in range(epochs):
        opt.zero_grad()
        loss = ((net(xs) - ys) ** 2).mean()
        loss.backward()
        opt.step()
    return net, mu, sd


def eval_policy(net, mu, sd, seeds, device="cpu"):
    import torch

    env = make_env()
    results = []
    for seed in seeds:
        def pol(obs):
            o = (obs - mu) / sd
            with torch.no_grad():
                return net(torch.tensor(o, dtype=torch.float32, device=device)).cpu().numpy()

        r = rollout(env, seed, pol)
        results.append({"seed": seed, "final_distance": r["final_distance"], "success": r["final_distance"] < SUCCESS_DIST})
    env.close()
    n = len(results)
    return {
        "seeds": seeds,
        "success_rate": round(sum(1 for r in results if r["success"]) / n, 3),
        "avg_distance": round(sum(r["final_distance"] for r in results) / n, 3),
        "results": results,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="sim_bc_arm.json")
    ap.add_argument("--demos", required=True, help="bc_arm_demos.jsonl")
    ap.add_argument("--model", required=True, help="bc_arm_model.pt")
    ap.add_argument("--train-seeds", type=int, default=20)
    ap.add_argument("--eval-seeds", type=int, default=6)
    ap.add_argument("--test-seeds", type=int, default=6)
    args = ap.parse_args()

    import torch

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    print(f"torch {torch.__version__}，训练设备：{device}")
    t0 = time.time()
    env = make_env()

    # 专家轨迹
    train_demos = []
    for seed in range(args.train_seeds):
        r = rollout(env, seed, expert_action)
        train_demos.append(r)
        print(f"专家 seed {seed}: 最终距离 {r['final_distance']}")
    env.close()

    eval_seeds = list(range(args.train_seeds, args.train_seeds + args.eval_seeds))
    # 独立测试 seed：只用于最终对比，避免"考卷复习"
    test_seeds = list(range(args.train_seeds + args.eval_seeds, args.train_seeds + args.eval_seeds + args.test_seeds))

    def run_iteration(name, demos):
        net, mu, sd = train_bc(demos, epochs=300, device=device)
        ev = eval_policy(net, mu, sd, eval_seeds, device=device)
        failed = [r["seed"] for r in ev["results"] if not r["success"]]
        print(f"{name}: 成功率 {ev['success_rate']:.0%}，平均距离 {ev['avg_distance']}，失败 {failed}")
        return net, mu, sd, ev, failed

    net1, mu1, sd1, ev1, failed1 = run_iteration("迭代1（专家演示）", train_demos)

    def eval_policy_policy(obs):
        import torch

        o = (obs - mu1) / sd1
        with torch.no_grad():
            return net1(torch.tensor(o, dtype=torch.float32, device=device)).cpu().numpy()

    # 坏例回灌：①失败 seed 的专家轨迹；②DAgger：用策略自己走过的状态打专家标签
    extra = []
    env2 = make_env()
    for seed in failed1:
        extra.append(rollout(env2, seed, expert_action))
    dagger = []
    for seed in eval_seeds:
        dagger.extend(dagger_states(env2, seed, eval_policy_policy, 100))
    env2.close()
    demos2 = train_demos + extra + [{"seed": -1, "traj": dagger, "steps": len(dagger), "final_distance": 0}]
    print(f"坏例回灌：新增 {len(extra)} 条专家轨迹 + {len(dagger)} 个 DAgger 状态")
    net2, mu2, sd2, ev2, failed2 = run_iteration("迭代2（坏例回灌后）", demos2)

    # 最终对比改用独立测试 seed（iter1 用 iter1 的模型）
    final1 = eval_policy(net1, mu1, sd1, test_seeds, device=device)
    final2 = eval_policy(net2, mu2, sd2, test_seeds, device=device)

    env_ce = make_env()
    expert_test = [rollout(env_ce, s, expert_action) for s in test_seeds]
    env_ce.close()
    expert_ceiling = round(sum(1 for r in expert_test if r["final_distance"] < SUCCESS_DIST) / len(test_seeds), 3)
    print(f"独立测试集：iter1 成功率 {final1['success_rate']:.0%} → iter2 {final2['success_rate']:.0%}")

    if final2["success_rate"] > final1["success_rate"]:
        verdict = "成功率提升"
    elif final2["success_rate"] == final1["success_rate"]:
        verdict = "持平"
    else:
        verdict = "下降"
    delta = round(final2["success_rate"] - final1["success_rate"], 3)

    os.makedirs(os.path.dirname(os.path.abspath(args.model)), exist_ok=True)
    torch.save({"state_dict": net2.state_dict(), "obs_dim": 10, "act_dim": 2, "mu": mu2.tolist(), "sd": sd2.tolist()}, args.model)
    with open(args.demos, "w", encoding="utf-8") as f:
        for ep in demos2:
            f.write(json.dumps({"seed": ep["seed"], "steps": ep["steps"]}, ensure_ascii=False) + "\n")

    report = {
        "task": "机械臂行为克隆闭环（MuJoCo Reacher，专家 PD → BC → 坏例回灌 → 再训）",
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "device": device,
        "expert_demos": len(train_demos),
        "added_demos": len(extra),
        "eval_seeds": eval_seeds,
        "test_seeds": test_seeds,
        "expert_ceiling": expert_ceiling,
        "iterations": [
            {"name": "iter1_专家演示", "demos": len(train_demos), "eval_success_rate": ev1["success_rate"], "eval_avg_distance": ev1["avg_distance"], "test_success_rate": final1["success_rate"], "test_avg_distance": final1["avg_distance"], "failed_seeds": failed1},
            {"name": "iter2_坏例回灌", "demos": len(demos2), "eval_success_rate": ev2["success_rate"], "eval_avg_distance": ev2["avg_distance"], "test_success_rate": final2["success_rate"], "test_avg_distance": final2["avg_distance"], "failed_seeds": failed2},
        ],
        "delta_success": delta,
        "verdict": verdict,
        "note": "专家控制本身在该仿真步数/阈值下有天花板；BC 模仿学习无法超越示范，回灌提升有限属正常现象。",
        "model": os.path.relpath(args.model, os.path.dirname(os.path.abspath(args.out))),
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_json_atomic(args.out, report)
    print(f"BC 成功率（独立测试集）：iter1 {final1['success_rate']:.0%} → iter2 {final2['success_rate']:.0%}（Δ {delta:+.0%}，{verdict}）")
    print(f"专家天花板（同测试集）：{expert_ceiling:.0%}")
    print(f"报告 {args.out}；模型 {args.model}；演示 {args.demos}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
