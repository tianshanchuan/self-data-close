-- 第 4 步：打分表里的每篇文档都必须是第 3 步保留的（--limit 时只是子集，所以只检查"不能多出来"）
select s.doc_id
from {{ source('pretrain', 'docs_scored') }} s
left join {{ source('pretrain', 'docs_dedup') }} d on d.doc_id = s.doc_id and d.kept
where d.doc_id is null
