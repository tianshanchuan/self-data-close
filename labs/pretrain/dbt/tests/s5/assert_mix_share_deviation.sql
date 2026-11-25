-- 第 5 步：分档配比的实际比例和目标比例偏差不能超过 2 个百分点
select recipe, bucket, target, actual, abs(actual - target) as deviation
from {{ source('pretrain', 'mix_shares') }}
where target is null or abs(actual - target) > 0.02
