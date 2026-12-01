-- 第 4 步（warn）：最大的主题簇不超过全体的 20%；超过说明聚类数太少或数据本身很单一，多样性选数会失效
{{ config(severity='warn') }}
select topic, count(*) as n, 1.0 * count(*) / sum(count(*)) over () as share
from {{ source('posttrain', 'convs_scored') }}
group by topic
having 1.0 * count(*) / sum(count(*)) over () > 0.2
