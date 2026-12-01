-- 第 5 步：数据卡片上的条数必须等于桥接表里该方案的实际条数
select k.recipe, k.convs, count(c.conv_id) as actual
from {{ source('posttrain', 'select_cards') }} k
left join {{ source('posttrain', 'select_convs') }} c on c.recipe = k.recipe
group by k.recipe, k.convs
having count(c.conv_id) <> k.convs
