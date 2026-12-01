-- 第 3 步：每条重复对话指向的簇代表必须存在且被保留，否则这组指令一条都没留下
select d.conv_id, d.dup_of_conv
from {{ source('posttrain', 'convs_dedup') }} d
left join {{ source('posttrain', 'convs_dedup') }} r on r.conv_id = d.dup_of_conv
where (d.dup_exact or d.dup_near) and (r.conv_id is null or not r.kept)
