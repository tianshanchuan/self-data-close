-- 第 2 步：每个来源的保留率在 50%–99% 之间；太低说明规则太严或数据格式解析错了，太高说明规则没起作用
select source, avg(case when kept then 1.0 else 0 end) as keep_rate
from {{ source('posttrain', 'convs_filtered') }}
group by source
having avg(case when kept then 1.0 else 0 end) not between 0.5 and 0.99
