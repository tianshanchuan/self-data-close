-- 第 4 步：第 3 步保留的每条对话都要有分数，一条不能少
select d.conv_id
from {{ source('posttrain', 'convs_dedup') }} d
left join {{ source('posttrain', 'convs_scored') }} s on s.conv_id = d.conv_id
where d.kept and (s.conv_id is null or s.rm_score is null)
