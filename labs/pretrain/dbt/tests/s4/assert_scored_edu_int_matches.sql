-- 第 4 步：edu_int 必须等于 edu_score 四舍五入后截到 [0, 5]，防止后处理写错
select doc_id, edu_score, edu_int
from {{ source('pretrain', 'docs_scored') }}
where edu_int <> greatest(0, least(5, cast(round(edu_score) as integer)))
