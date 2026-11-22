-- 方法学断言：切片 Δ 的点估计必须落在其 95% CI 内（bootstrap 缺陷的回归保护，容差 1e-4）
select metrics_sha1, slice, delta, ci_lo, ci_hi
from {{ source('iceberg_marts', 'eval_slices') }}
where ci_lo is not null and ci_hi is not null
  and (delta < ci_lo - 0.0001 or delta > ci_hi + 0.0001)
