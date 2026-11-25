-- 环视阶段 2：同一场景同一通道的时间戳必须严格递增（间隔 ≤ 0 说明乱序或重复）
select scene, channel, timestamp, interval_ms
from {{ source('iceberg_dwd', 'sweep_intervals') }}
where interval_ms is not null and interval_ms <= 0
