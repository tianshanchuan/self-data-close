-- 方法学断言：整体 Δ 的点估计必须落在 95% CI 内
select metrics_sha1, delta, ci_lo, ci_hi
from {{ source('iceberg_marts', 'eval_runs') }}
where ci_lo is not null and ci_hi is not null
  and (delta < ci_lo - 0.0001 or delta > ci_hi + 0.0001)
