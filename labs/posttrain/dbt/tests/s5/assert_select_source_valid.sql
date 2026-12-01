-- 第 5 步：方案里的每条对话都必须来自第 4 步打过分的对话（血缘核对）
select c.recipe, c.conv_id
from {{ source('posttrain', 'select_convs') }} c
left join {{ source('posttrain', 'convs_scored') }} s on s.conv_id = c.conv_id
where s.conv_id is null
