-- 第 7 步：结论必须和置信区间一致："显著更好"要求两个置信区间下限都大于 0
select recipe, verdict, ci_lo, lc_ci_lo
from {{ source('posttrain', 'sft_compare') }}
where (verdict = '显著更好' and not (ci_lo > 0 and lc_ci_lo > 0))
   or (verdict = '可能只是变长' and not (ci_lo > 0 and lc_ci_lo <= 0))
   or (verdict = '显著更差' and not (ci_hi < 0))
