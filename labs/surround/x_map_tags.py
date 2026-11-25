"""延展 C：用 nuScenes 地图扩展给片段加道路标签：是否在路口、到最近人行横道的距离。

前置：nuScenes 官网下载 "Map expansion"（v1.3），解压到 NU_ROOT/maps/expansion/
     需要 nuscenes-devkit（.venv-nu 里已装）
运行：python labs/surround/x_map_tags.py
"""
import os

import pandas as pd
from shapely.geometry import Point
from nuscenes.map_expansion.map_api import NuScenesMap
from nuscenes.nuscenes import NuScenes

import lab_env as E

wide_p = os.path.join(E.OUT, "scene", "scene_tag_wide.parquet")
if not os.path.isfile(wide_p):
    raise SystemExit("先运行 s3_clips.py 生成片段标签")
nusc = NuScenes(version="v1.0-mini", dataroot=E.NU_ROOT, verbose=False)
maps = {}
wide = pd.read_parquet(wide_p)
in_inter, ped_dist = [], []
for r in wide.itertuples():
    s = nusc.get("sample", r.first_sample_token)
    loc = nusc.get("log", nusc.get("scene", s["scene_token"])["log_token"])["location"]
    m = maps.setdefault(loc, NuScenesMap(dataroot=E.NU_ROOT, map_name=loc))
    x, y = nusc.get("ego_pose", nusc.get("sample_data", s["data"]["LIDAR_TOP"])["ego_pose_token"])["translation"][:2]
    rec = m.layers_on_point(x, y)                                   # 自车所在位置的各图层（返回各层的 token）
    seg = rec.get("road_segment")
    in_inter.append(bool(seg) and bool(m.get("road_segment", seg).get("is_intersection", False)))
    near = m.get_records_in_radius(x, y, 50, ["ped_crossing"])["ped_crossing"]
    d = None
    for tok in near:
        poly = m.extract_polygon(m.get("ped_crossing", tok)["polygon_token"])
        dd = poly.distance(Point(x, y))
        d = dd if d is None else min(d, dd)
    ped_dist.append(round(d, 1) if d is not None else None)
wide["at_intersection"] = in_inter
wide["nearest_ped_crossing_m"] = ped_dist
print(wide[["clip_id", "at_intersection", "nearest_ped_crossing_m"]].head(15).to_string(index=False))
print(f"\n在路口的片段 {int(wide.at_intersection.sum())}/{len(wide)}")
wide.to_parquet(wide_p, index=False)
E.to_iceberg(wide, "ads.scene_tag_wide", ["scene"])
