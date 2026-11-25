"""阶段 5.3：存储成本看板——按通道和"保留等级"统计存储，估算保留策略能省多少。

保留策略（可改）：
  训练集里用到的关键帧图片  → 永久（hot）
  其它关键帧                 → 保留 90 天（warm）
  sweeps 非关键帧            → 保留 30 天（cold）
输入：raw.sensor_files（阶段 1.3 生成）；可选 --trainset 指定训练集 manifest，用来标记"入选训练集"
输出：各等级容量、按 ¥/GB/月 的月成本、一年总量对比（全保留 vs 按策略）

运行：python labs/surround/s5_cost.py --daily-scale 200 --price-hot 0.12 --price-cold 0.03
"""
import argparse

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--daily-scale", type=float, default=200, help="把 mini 的数据量当作 1 辆车 1 天，乘以车辆数")
ap.add_argument("--price-hot", type=float, default=0.12, help="标准存储 ¥/GB/月（示例值，按你的云厂商改）")
ap.add_argument("--price-cold", type=float, default=0.03, help="低频/归档存储 ¥/GB/月（示例值）")
args = ap.parse_args()

df = E.trino_df("""
SELECT channel, modality, is_key_frame, count(*) AS files, sum(bytes) / 1e9 AS gb
FROM iceberg.raw.sensor_files GROUP BY 1, 2, 3
""")
df["tier"] = df.apply(lambda r: "warm(90d)" if r.is_key_frame else "cold(30d)", axis=1)
print(df.groupby(["modality", "tier"]).gb.sum().round(3).to_string())

day_gb = df.gb.sum() * args.daily_scale
key_gb = df[df.is_key_frame].gb.sum() * args.daily_scale
sweep_gb = day_gb - key_gb
keep_all = day_gb * 365                                       # 全部永久保留一年后的总量
policy = key_gb * 90 + sweep_gb * 30                          # 稳态：关键帧留 90 天、sweeps 留 30 天
month_all = keep_all * args.price_hot
month_policy = key_gb * 90 * args.price_hot + sweep_gb * 30 * args.price_cold
print(f"\n假设每天 {args.daily_scale:.0f} 份 mini 的数据量：每天 {day_gb:,.0f} GB（关键帧 {key_gb:,.0f} / sweeps {sweep_gb:,.0f}）")
print(f"一年后全保留：{keep_all/1e3:,.1f} TB，月存储费约 ¥{month_all:,.0f}")
print(f"按保留策略稳态：{policy/1e3:,.1f} TB，月存储费约 ¥{month_policy:,.0f}（节省 {1 - month_policy / month_all:.0%}）")
print("注：价格是示例参数，训练集永久保留部分很小，未单列；真实估算请用你所在云的价格表。")
