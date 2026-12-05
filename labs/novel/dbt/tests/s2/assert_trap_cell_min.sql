-- 第 6 条：状态陷阱题每格不少于 30 题（不足的格子在报告里标统计力不足，但不能悄悄放过）
select split, cell_type, cell_dist, n
from {{ source('novel', 'cells') }}
where split in ('dev', 'test', 'ood') and n < 30
