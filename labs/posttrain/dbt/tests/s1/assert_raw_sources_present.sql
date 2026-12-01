-- 第 1 步：三个来源都要有数据，且训练池至少 1 万条
select 'total' as what, count(*) as n from {{ source('posttrain', 'convs_raw') }} having count(*) < 10000
union all
select s.source, count(r.conv_id)
from (select 'ultrachat' as source union all select 'dolly' union all select 'alpaca') s
left join {{ source('posttrain', 'convs_raw') }} r on r.source = s.source
group by s.source having count(r.conv_id) = 0
