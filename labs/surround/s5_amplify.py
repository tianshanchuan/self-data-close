"""阶段 5.1：把 mini 的元数据按场景复制放大 N 倍，模拟车队规模（只复制元数据，不复制图片）。

每份副本：场景名加后缀 _rXX，token 加前缀，时间戳整体后移，文件路径不变（多份元数据指向同一批图片）。
可选 --skew：让其中一个场景放大 20 倍，制造数据倾斜。
输出：out/meta_x<N>/ —— 用 NU_META 指向它，就能让任意练习脚本跑在放大后的数据上。

运行：python labs/surround/s5_amplify.py --times 50
      python labs/surround/s5_amplify.py --times 20 --skew
"""
import argparse
import json
import os
import shutil

import lab_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--times", type=int, default=50)
ap.add_argument("--skew", action="store_true", help="第一个场景额外放大 20 倍，制造倾斜")
args = ap.parse_args()

dst = os.path.join(E.OUT, f"meta_x{args.times}{'_skew' if args.skew else ''}")
if os.path.isdir(dst):
    shutil.rmtree(dst)
os.makedirs(dst)
TOKEN_FIELDS = {"token", "sample_token", "scene_token", "next", "prev", "first_sample_token", "last_sample_token",
                "ego_pose_token", "instance_token", "first_annotation_token", "last_annotation_token", "log_token"}
TIME_FIELDS = {"timestamp"}
copy_tables = ["scene", "sample", "sample_data", "ego_pose", "sample_annotation", "instance"]
static_tables = ["calibrated_sensor", "sensor", "category", "attribute", "visibility", "log", "map"]
first_scene = sorted(E.table("scene"), key=lambda s: s["name"])[0]["token"]


def rewrite(rec, k, shift_us):
    r = dict(rec)
    for f in TOKEN_FIELDS & r.keys():
        if r[f] and f != "log_token":
            r[f] = f"r{k:03d}{r[f]}"
    for f in TIME_FIELDS & r.keys():
        r[f] = r[f] + shift_us
    if "name" in r and str(r["name"]).startswith("scene-"):
        r["name"] = f"{r['name']}_r{k:03d}"
    return r


sample_scene = {s["token"]: s["scene_token"] for s in E.table("sample")}
for t in copy_tables:
    src = E.table(t)
    out = []
    for k in range(args.times):
        for rec in src:
            out.append(rewrite(rec, k, k * 3_600_000_000))
    if args.skew:  # 倾斜：第一个场景再多复制 20 份
        for k in range(args.times, args.times + 20):
            for rec in src:
                sc = rec.get("scene_token") or sample_scene.get(rec.get("sample_token"), "") or rec.get("token")
                if sc == first_scene:
                    out.append(rewrite(rec, k, k * 3_600_000_000))
    json.dump(out, open(os.path.join(dst, t + ".json"), "w"))
    print(f"{t}: {len(src)} → {len(out)}")
for t in static_tables:
    p = os.path.join(E.NU_META, t + ".json")
    if os.path.isfile(p):
        shutil.copy(p, dst)
print(f"放大后的元数据：{dst}\n用法：NU_META={dst} python labs/surround/s2_sync_stats.py")
