-- 第 1 步：dev、test 各至少 100 条；为空时上一条断言会"空通过"，这条兜住前提
select split, count(*) as n
from (select 'dev' as split union all select 'test') s
left join {{ source('posttrain', 'heldout') }} h using (split)
group by split
having count(h.conv_id) < 100
