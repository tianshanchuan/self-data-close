-- 第 1 步：固定验证集和训练候选池不能有同一篇文档（按 doc_id），也不能有正文完全相同的文档（按 sha1）；两张表为空或 sha1 为空值时 join 也返回 0 行，这些前提由 assert_raw_min_docs、assert_heldout_size 和 sha1 的 not_null 测试兜住
select 'doc_id' as by_key, v.doc_id as key_value
from {{ source('pretrain', 'heldout_val') }} v
join {{ source('pretrain', 'docs_raw') }} d on d.doc_id = v.doc_id
union all
select 'sha1', v.sha1
from {{ source('pretrain', 'heldout_val') }} v
join {{ source('pretrain', 'docs_raw') }} d on d.sha1 = v.sha1
