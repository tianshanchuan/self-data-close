-- 每个门禁判定都能在 eval_runs 里找到它判定的那次评测（血缘完整）
select g.gate_key, g.metrics_sha1
from {{ source('iceberg_marts', 'gate_decisions') }} g
left join {{ source('iceberg_marts', 'eval_runs') }} e on g.metrics_sha1 = e.metrics_sha1
where e.metrics_sha1 is null
