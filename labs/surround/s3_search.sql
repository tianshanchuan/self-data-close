-- 阶段 3.2：场景检索 SQL（在 DBeaver 里连 Trino 执行；目录 iceberg）
-- 每一条都对应一个真实的"找数据"需求

-- 1) 夜间 + 有行人 + 自车转弯
SELECT clip_id, scene, motion, n_pedestrian, nearest_ped_m
FROM iceberg.ads.scene_tag_wide
WHERE is_night AND n_pedestrian >= 3 AND motion LIKE 'turn%'
ORDER BY n_pedestrian DESC;

-- 2) 近距离行人（10 米内），按距离排序：行人安全类难例
SELECT clip_id, scene, nearest_ped_m, avg_speed_mps
FROM iceberg.ads.scene_tag_wide
WHERE nearest_ped_m < 10
ORDER BY nearest_ped_m;

-- 3) 高密度交通（车辆 ≥ 20）且在移动
SELECT clip_id, scene, n_vehicle, avg_speed_mps
FROM iceberg.ads.scene_tag_wide
WHERE n_vehicle >= 20 AND motion <> 'stop';

-- 4) 标签覆盖度：每种组合有多少片段——数量少的组合就是"数据需求"
SELECT is_night, is_rain, motion, count(*) AS clips
FROM iceberg.ads.scene_tag_wide
GROUP BY 1, 2, 3
ORDER BY clips;

-- 5) 维度表关联：每个片段最多同时出现多少骑行者（从明细表 clip_objects 查）
SELECT w.clip_id, w.motion, o.max_count AS cyclists, o.nearest_m
FROM iceberg.ads.scene_tag_wide w
JOIN iceberg.dws.clip_objects o ON o.clip_id = w.clip_id AND o.obj_group = 'cyclist'
WHERE o.max_count > 0
ORDER BY o.max_count DESC;

-- 6) 场景级汇总：每个场景的片段数、夜间占比、平均车速
SELECT scene, count(*) AS clips, avg(CASE WHEN is_night THEN 1.0 ELSE 0 END) AS night_share,
       round(avg(avg_speed_mps), 2) AS avg_speed
FROM iceberg.ads.scene_tag_wide
GROUP BY scene
ORDER BY scene;
