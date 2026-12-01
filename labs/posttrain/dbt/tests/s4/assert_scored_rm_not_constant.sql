-- 第 4 步：奖励分的标准差不能接近 0；全一样说明模型没加载对或输入拼错了
select stddev(rm_score) as sd, count(*) as n
from {{ source('posttrain', 'convs_scored') }}
having stddev(rm_score) < 0.1
