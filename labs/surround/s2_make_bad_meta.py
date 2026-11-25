"""阶段 2.3：故意制造坏数据，验证"投影叠加图"和"dbt 断言"能不能发现问题。

在元数据副本 out/meta_bad 里做三种破坏（原始数据不动）：
1. CAM_FRONT 外参平移 +0.5m（y 方向）→ 投影整体错位
2. 某个场景 CAM_BACK 关键帧时间戳 +120ms → 相机-雷达失步
3. 删掉若干关键帧的 CAM_FRONT_LEFT → 6 路相机不齐

运行：python labs/surround/s2_make_bad_meta.py
之后：NU_META=labs/surround/out/meta_bad python labs/surround/s2_project_lidar.py --tag bad
      NU_META=labs/surround/out/meta_bad python labs/surround/s2_sync_stats.py   （再跑 dbt 断言应失败）
"""
import json
import os
import shutil

import lab_env as E

dst = os.path.join(E.OUT, "meta_bad")
if os.path.isdir(dst):
    shutil.rmtree(dst)
shutil.copytree(E.NU_META, dst)


def load(n):
    return json.load(open(os.path.join(dst, n + ".json"), encoding="utf-8"))


def save(n, data):
    json.dump(data, open(os.path.join(dst, n + ".json"), "w", encoding="utf-8"))


ch = E.calib_channel()
# 1) 外参平移
cs = load("calibrated_sensor")
for c in cs:
    if ch[c["token"]][0] == "CAM_FRONT":
        c["translation"][1] += 0.5
save("calibrated_sensor", cs)

# 2) 时间戳偏移  3) 删相机
sd = load("sample_data")
scene0 = sorted(E.table("scene"), key=lambda s: s["name"])[0]
samples0 = {s["token"] for s in E.table("sample") if s["scene_token"] == scene0["token"]}
shifted = dropped = 0
keep = []
for r in sd:
    c = ch[r["calibrated_sensor_token"]][0]
    if r["is_key_frame"] and r["sample_token"] in samples0 and c == "CAM_BACK":
        r["timestamp"] += 120_000
        shifted += 1
    if r["is_key_frame"] and c == "CAM_FRONT_LEFT" and dropped < 8:
        dropped += 1
        continue
    keep.append(r)
save("sample_data", keep)
print(f"已生成 {dst}：CAM_FRONT 外参 y+0.5m；{scene0['name']} 的 CAM_BACK 时间戳 +120ms（{shifted} 帧）；删除 {dropped} 帧 CAM_FRONT_LEFT")
