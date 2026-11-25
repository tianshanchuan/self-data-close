-- 第 3 步：保留下来的文档里，归一化正文指纹不能重复（精确去重的结果核对）
select norm_sha1, count(*) as n
from {{ source('pretrain', 'docs_dedup') }}
where kept
group by norm_sha1
having count(*) > 1
