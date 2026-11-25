-- 第 3 步：去重的输入必须正好是第 2 步保留的文档——不多（混进了被过滤的）、不少（丢了文档）
select coalesce(d.doc_id, f.doc_id) as doc_id,
       case when f.doc_id is null then '去重表里有、但第 2 步没保留' else '第 2 步保留了、但去重表里没有' end as problem
from {{ source('pretrain', 'docs_dedup') }} d
full outer join (select doc_id from {{ source('pretrain', 'docs_filtered') }} where kept) f on f.doc_id = d.doc_id
where d.doc_id is null or f.doc_id is null
