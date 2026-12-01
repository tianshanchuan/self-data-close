-- 第 9 步（warn）：独立奖励模型同意标签的比例至少 60%；太低说明标签噪声大，或奖励模型和标注者的偏好不一致
{{ config(severity='warn') }}
select avg(case when rm_margin > 0 then 1.0 else 0 end) as agree
from {{ source('posttrain', 'pref_pairs') }}
having avg(case when rm_margin > 0 then 1.0 else 0 end) < 0.6
