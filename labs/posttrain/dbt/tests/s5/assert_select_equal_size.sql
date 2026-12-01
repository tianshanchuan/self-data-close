-- 第 5 步：除 full 外，所有方案的条数必须相同，对比才公平
select recipe, convs
from {{ source('posttrain', 'select_cards') }}
where recipe <> 'full' and convs <> (select max(convs) from {{ source('posttrain', 'select_cards') }} where recipe = 'random')
