-- 轮次看板断言：
-- 1) 每一轮必须有 round_key（评测指纹）——没有的是第三档之前的旧口径记录（重复记录、旧 bootstrap CI），不得入湖；
-- 2) 整体 Δ 与目标切片 Δ 的点估计必须落在各自 95% CI 内（旧 bootstrap 缺陷的回归保护，容差 1e-4）。
select round, round_key, delta, ci_lo, ci_hi, target_delta, target_ci_lo, target_ci_hi,
       case when round_key is null or round_key = '' then 'missing_round_key'
            when delta < ci_lo - 0.0001 or delta > ci_hi + 0.0001 then 'delta_outside_ci'
            else 'target_delta_outside_ci' end as reason
from {{ source('iceberg_marts', 'rounds') }}
where round_key is null or round_key = ''
   or (ci_lo is not null and ci_hi is not null and (delta < ci_lo - 0.0001 or delta > ci_hi + 0.0001))
   or (target_ci_lo is not null and target_ci_hi is not null
       and (target_delta < target_ci_lo - 0.0001 or target_delta > target_ci_hi + 0.0001))
