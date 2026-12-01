-- 第 7 步：所有训练过的方案（不含只评测的）配置指纹必须相同
select config_key, count(*) as runs
from {{ source('posttrain', 'sft_runs') }}
where not eval_only and split = 'test'
group by config_key
having (select count(distinct config_key) from {{ source('posttrain', 'sft_runs') }} where not eval_only and split = 'test') > 1
