-- 环视阶段 2：6 路相机齐全率必须 ≥ 99%（返回行 = 违规）
select full_rate
from (
  select avg(case when n_cams = 6 then 1.0 else 0.0 end) as full_rate
  from {{ source('iceberg_dwd', 'frame_sync') }}
) t
where full_rate < 0.99
