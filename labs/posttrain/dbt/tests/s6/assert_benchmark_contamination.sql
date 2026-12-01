-- 第 6 步：公开评测题（IFEval、MT-Bench）的污染必须为 0；后训练数据量小，一道题泄漏都会明显影响分数
select recipe, eval_name, contaminated
from {{ source('posttrain', 'decontam_report') }}
where eval_name not like 'heldout_%' and contaminated > 0
