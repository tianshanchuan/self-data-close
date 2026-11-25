-- 第 3 步：近似重复必须指向一个"被保留"的簇代表；代表文档自己不能也是重复
select d.doc_id, d.dup_of_doc, r.kept as rep_kept
from {{ source('pretrain', 'docs_dedup') }} d
left join {{ source('pretrain', 'docs_dedup') }} r on r.doc_id = d.dup_of_doc
where d.dup_minhash and (d.dup_of_doc is null or r.doc_id is null or not r.kept)
