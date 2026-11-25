-- 第 7 步：置信区间必须包含点估计，且结论和区间一致（上界 < 0 才能说"显著更好"，下界 > 0 才能说"显著更差"）
select recipe, delta, ci_lo, ci_hi, verdict
from {{ source('pretrain', 'ablation_compare') }}
where ci_lo > delta + 1e-9 or ci_hi < delta - 1e-9
   or (verdict = '显著更好'   and not ci_hi < 0)
   or (verdict = '显著更差'   and not ci_lo > 0)
   or (verdict = '无显著差异' and (ci_hi < 0 or ci_lo > 0))
