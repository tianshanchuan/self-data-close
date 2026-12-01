-- 第 8 步：定向补进来的对话不能是 qd 已经选过的，否则等于没补
select e.conv_id
from {{ source('posttrain', 'loop_extra') }} e
join {{ source('posttrain', 'select_convs') }} c on c.conv_id = e.conv_id and c.recipe = 'qd'
