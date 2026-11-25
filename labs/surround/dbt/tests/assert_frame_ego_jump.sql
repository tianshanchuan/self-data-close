-- 环视阶段 2：相邻关键帧自车位移必须 < 5m（关键帧约 0.5s 一帧，5m 对应约 36km/h 以上的突变）
select scene, sample_token, ego_jump_m
from {{ source('iceberg_dwd', 'frame_sync') }}
where ego_jump_m >= 5
