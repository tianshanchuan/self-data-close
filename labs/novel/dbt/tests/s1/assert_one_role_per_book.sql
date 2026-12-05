-- 工作台方案第八节第 1 条：每本书恰有一个角色（group）。
-- 注意断言对象是「书」，不是「章」：A 组书本来就有 train / val_block / buffer 三种章角色。
select book_id, count(distinct book_group) as n_groups
from {{ source('novel', 'books') }}
group by book_id
having count(distinct book_group) <> 1
