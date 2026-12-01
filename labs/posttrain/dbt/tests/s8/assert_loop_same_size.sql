-- 第 8 步：qd_loop 和 qd 的条数必须相同，才能证明提升来自"补对了数据"而不是"数据变多了"
select a.convs as qd, b.convs as qd_loop
from {{ source('posttrain', 'select_cards') }} a
join {{ source('posttrain', 'select_cards') }} b on a.recipe = 'qd' and b.recipe = 'qd_loop'
where a.convs <> b.convs
