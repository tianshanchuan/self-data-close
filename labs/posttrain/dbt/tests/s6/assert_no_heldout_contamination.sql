-- 第 6 步：训练方案和固定评测集（dev、test）的指令重叠必须为 0
select recipe, eval_name, contaminated
from {{ source('posttrain', 'decontam_report') }}
where eval_name like 'heldout_%' and contaminated > 0
