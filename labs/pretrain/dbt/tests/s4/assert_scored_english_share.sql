-- 第 4 步：英文占比应 ≥ 90%（FineWeb 本身是英文语料，明显偏低说明语言识别或输入出了问题）
select en_share
from (select avg(case when lang = 'en' then 1.0 else 0.0 end) as en_share from {{ source('pretrain', 'docs_scored') }}) t
where en_share < 0.9
