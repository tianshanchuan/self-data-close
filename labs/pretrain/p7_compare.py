"""第 7 步（对比）：汇总各方案的验证 loss，相对基线做配对 bootstrap 置信区间，画学习曲线。

配对的意思：所有方案在完全相同的验证批次上评估，所以可以逐批相减再重抽样，比两组独立比较更灵敏。
差值 = 方案 loss − 基线 loss，< 0 表示更好；95% CI 上界 < 0 才算"显著更好"。
多个种子时，先把同方案各种子的逐批 loss 取平均。

运行：python labs/pretrain/p7_compare.py --baseline raw
"""
import argparse
import glob
import json
import os
from collections import defaultdict  # 带默认值的字典：访问不存在的键时自动创建一个空列表

import matplotlib
matplotlib.use("Agg")  # 不弹出窗口，直接把图画到文件
import matplotlib.pyplot as plt
plt.rcParams["font.sans-serif"] = ["PingFang SC", "Arial Unicode MS", "Heiti SC", "DejaVu Sans"]  # 中文标题不显示成方框
plt.rcParams["axes.unicode_minus"] = False  # 坐标轴负号正常显示
import numpy as np

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--baseline", default="raw")  # 作为对照的方案
ap.add_argument("--boot", type=int, default=5000)  # bootstrap 重抽样次数
args = ap.parse_args()

res = defaultdict(list)  # 方案名 → 各个种子的结果列表
for f in glob.glob(os.path.join(E.STEP["07_ablation"], "*", "result.json")):  # * 匹配每个"方案_种子"子目录
    r = json.load(open(f))
    res[r["recipe"]].append(r)
if args.baseline not in res:
    raise SystemExit(f"还没有基线 {args.baseline} 的结果，先运行 p7_train.py --recipe {args.baseline}")
per = {k: np.mean([r["final_val_losses"] for r in v], axis=0) for k, v in res.items()}  # 同方案多个种子按批次位置取平均（axis=0 沿种子方向求均值）
base = per[args.baseline]
rng = np.random.default_rng(0)
rows = []
for k, v in sorted(per.items(), key=lambda x: x[1].mean()):  # 按平均 loss 从低到高排序；x 是 (方案名, 数组) 元组
    d = v - base  # 配对差值：同一批验证数据上，方案 loss − 基线 loss
    boots = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(args.boot)]  # bootstrap：有放回地重抽批次再求均值，重复 boot 次
    lo, hi = np.percentile(boots, [2.5, 97.5])  # 取 2.5% 和 97.5% 分位数，得到 95% 置信区间
    verdict = "基线" if k == args.baseline else "显著更好" if hi < 0 else "显著更差" if lo > 0 else "无显著差异"  # 连续的条件表达式，从左往右依次判断
    card = res[k][0]["data_card"]
    rows.append((k, len(res[k]), v.mean(), d.mean(), lo, hi, verdict, card["docs"], card["tokens"]))
json.dump([{"recipe": k, "seeds": n, "val_loss": float(m), "delta": float(dm), "ci_lo": float(lo), "ci_hi": float(hi), "verdict": v, "baseline": args.baseline} for k, n, m, dm, lo, hi, v, _, _ in rows], open(os.path.join(E.STEP["07_ablation"], "compare.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)  # 对比结果存盘：入湖后 dbt 检查置信区间和结论是否自洽
print(f"{'方案':10s}{'种子':>4s}{'val_loss':>10s}{'Δ':>9s}{'95% CI':>22s}  结论      文档数   token")  # :>4s 右对齐占 4 格
for k, n, m, dm, lo, hi, v, docs, tok in rows:  # 元组解包：一次取出 9 个值
    print(f"{k:10s}{n:>4d}{m:>10.4f}{dm:>+9.4f}   [{lo:+.4f}, {hi:+.4f}]  {v:8s}{docs:>8d}{tok:>12,}")  # :>+9.4f 右对齐占 9 格、总带正负号、4 位小数

plt.figure(figsize=(8, 5))  # 画布大小，单位英寸
for k, v in res.items():
    c = v[0]["curve"]  # 每个方案取第一个种子的学习曲线
    plt.plot([p["step"] for p in c], [p["val_loss"] for p in c], label=k, lw=2 if k != args.baseline else 1.2)  # lw 是线宽，基线画细一点
plt.xlabel("训练步数")
plt.ylabel("固定验证集 loss")
plt.title("同模型、同 token 预算，只换数据")
plt.legend(frameon=False)  # 图例不加边框
plt.grid(alpha=.2)  # 浅色网格线
out = os.path.join(E.STEP["07_ablation"], "curves.png")
plt.savefig(out, dpi=110, bbox_inches="tight")  # bbox_inches="tight" 裁掉多余白边
print(f"学习曲线：{out}")
