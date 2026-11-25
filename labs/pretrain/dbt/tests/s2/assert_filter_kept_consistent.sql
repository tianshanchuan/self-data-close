-- 第 2 步：kept 必须和 removed_by 一致——保留的文档没有删除原因，被删的文档必须写明是哪条规则删的
select doc_id, kept, removed_by
from {{ source('pretrain', 'docs_filtered') }}
where (kept and coalesce(removed_by, '') <> '')
   or (not kept and coalesce(removed_by, '') = '')
