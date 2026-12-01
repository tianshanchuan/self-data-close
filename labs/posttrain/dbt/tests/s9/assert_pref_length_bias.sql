-- 第 9 步（warn）：质检后保留的数据里，chosen 更长的比例不超过 75%；超过说明 DPO 很可能教模型"写长"
{{ config(severity='warn') }}
select avg(case when len_chosen > len_rejected then 1.0 else 0 end) as chosen_longer
from {{ source('posttrain', 'pref_pairs') }}
where kept
having avg(case when len_chosen > len_rejected then 1.0 else 0 end) > 0.75
