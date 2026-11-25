-- 第 7 步：所有消融训练的模型结构、步数、批大小、学习率必须完全相同，否则差异不能归因于数据
select count(distinct config_key) as configs, array_agg(distinct config_key) as config_keys
from {{ source('pretrain', 'ablation_runs') }}
having count(distinct config_key) > 1
