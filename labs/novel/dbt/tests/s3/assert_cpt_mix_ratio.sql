-- 第 7 条：cpt_mix 的 token 数与 manifest 一致，实际配比与目标（0.2）误差不超过 1%
select recipe, name, n_windows, n_tokens, ctx, achieved_ratio
from {{ source('novel', 'cpt_mix') }}
where name like 'train_e%'
  and (n_tokens <> n_windows * ctx or abs(achieved_ratio - 0.2) > 0.01)
