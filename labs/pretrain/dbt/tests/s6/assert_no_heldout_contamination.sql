-- 第 6 步：13-gram 检测下，训练文档与固定验证集的重叠必须为 0（否则第 7 步验证 loss 会偏低）
select recipe, contaminated_docs
from {{ source('pretrain', 'decontam_report') }}
where eval_name = 'heldout_val' and contaminated_docs > 0
