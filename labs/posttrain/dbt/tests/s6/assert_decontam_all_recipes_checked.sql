-- 第 6 步：第 5 步的每个方案都要有去污染报告，漏检的方案不能进入训练
select k.recipe
from {{ source('posttrain', 'select_cards') }} k
left join (select distinct recipe from {{ source('posttrain', 'decontam_report') }}) r on r.recipe = k.recipe
where r.recipe is null
