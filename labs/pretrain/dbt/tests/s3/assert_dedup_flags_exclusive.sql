-- 第 3 步：一篇文档只能被一级去重删掉（精确、URL、MinHash 互斥），且 kept = 三个标记都为假
select doc_id, dup_exact, dup_url, dup_minhash, kept
from {{ source('pretrain', 'docs_dedup') }}
where (case when dup_exact then 1 else 0 end + case when dup_url then 1 else 0 end + case when dup_minhash then 1 else 0 end) > 1
   or kept <> (not (dup_exact or dup_url or dup_minhash))  -- Trino 不接受 "<> not ..."，not 表达式必须整体加括号
