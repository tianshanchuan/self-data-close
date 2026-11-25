-- 第 1 步：固定验证集必须正好 2000 篇；为空时 assert_heldout_disjoint 的 join 会返回 0 行而"空通过"，这条断言兜住这个前提
select count(*) as docs
from {{ source('pretrain', 'heldout_val') }}
having count(*) <> 2000
