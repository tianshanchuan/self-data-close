"""阶段 4.1：训练集绑定 Iceberg 快照——任何时候都能用快照 ID 读回"当时那份数据"。

做法：
1. 查 Iceberg 元数据表 <table>$snapshots，拿当前最新 snapshot_id
2. 把快照 ID、表名、行数、数据指纹写进 out/train_sets/<name>.json（训练集卡片）
3. 演示时间旅行：先往表里追加一行"脏数据"，再用 FOR VERSION AS OF 读回旧快照，证明结果不受影响

运行：python labs/surround/s4_snapshot_bind.py --table ads.scene_tag_wide --name night_v1 --where "is_night"
"""
import argparse
import hashlib
import json
import os
import time

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--table", default="ads.scene_tag_wide")
ap.add_argument("--name", default="trainset_v1")
ap.add_argument("--where", default="1=1", help="训练集筛选条件（SQL WHERE 子句）")
ap.add_argument("--demo-time-travel", action="store_true", help="追加一行再回读旧快照，演示可复现")
args = ap.parse_args()

t = args.table
_, snaps = E.trino(f'SELECT snapshot_id, committed_at FROM iceberg.{t.split(".")[0]}."{t.split(".")[1]}$snapshots" ORDER BY committed_at DESC LIMIT 1')
snap_id = snaps[0][0]
sql = f"SELECT clip_id FROM iceberg.{t} FOR VERSION AS OF {snap_id} WHERE {args.where} ORDER BY clip_id"
_, rows = E.trino(sql)
ids = [r[0] for r in rows]
fp = hashlib.sha1(",".join(ids).encode()).hexdigest()[:16]
card = {"name": args.name, "table": f"iceberg.{t}", "snapshot_id": snap_id, "where": args.where,
        "rows": len(ids), "clip_ids_sha1": fp, "query": sql, "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}
os.makedirs(os.path.join(E.OUT, "train_sets"), exist_ok=True)
p = os.path.join(E.OUT, "train_sets", f"{args.name}.json")
json.dump(card, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"训练集 {args.name}：{len(ids)} 个片段，快照 {snap_id}，指纹 {fp}\n卡片：{p}")

if args.demo_time_travel:
    E.spark_sql(f"INSERT INTO demo.{t} SELECT * FROM demo.{t} LIMIT 1;")
    _, now = E.trino(f"SELECT count(*) FROM iceberg.{t} WHERE {args.where}")
    _, old = E.trino(f"SELECT count(*) FROM iceberg.{t} FOR VERSION AS OF {snap_id} WHERE {args.where}")
    print(f"追加一行后：当前版本 {now[0][0]} 行，快照 {snap_id} 仍是 {old[0][0]} 行 → 训练集可复现")
