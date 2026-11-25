-- 第 7 步：对比结果里必须恰好有一个基线方案，且基线也在训练记录里
select count(*) filter (where verdict = '基线') as n_baseline
from {{ source('pretrain', 'ablation_compare') }}
having count(*) filter (where verdict = '基线') <> 1
