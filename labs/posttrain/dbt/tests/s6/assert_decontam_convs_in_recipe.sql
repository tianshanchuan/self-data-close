-- 第 6 步：污染明细里的对话必须属于被检查的方案
select d.recipe, d.conv_id
from {{ source('posttrain', 'decontam_convs') }} d
left join {{ source('posttrain', 'select_convs') }} c on c.recipe = d.recipe and c.conv_id = d.conv_id
where c.conv_id is null
