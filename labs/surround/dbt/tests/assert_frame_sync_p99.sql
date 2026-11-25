-- 环视阶段 2：相机-激光雷达最大时间差的 p99 必须 < 55ms（返回行 = 违规）
-- 依赖表 iceberg.dwd.frame_sync（labs/surround/s2_sync_stats.py 生成）
select p99_ms
from (
  select approx_percentile(max_abs_dt_ms, 0.99) as p99_ms
  from {{ source('iceberg_dwd', 'frame_sync') }}
  where max_abs_dt_ms is not null
) t
where p99_ms >= 55
