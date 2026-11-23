-- 版本内各 split 的图片占比之和 = 100（容差 0.1）
select dataset_node, dataset_version, sum(image_share_pct) as total
from {{ source('iceberg_marts', 'dataset_quality') }}
where {{ version_scope() }}
group by dataset_node, dataset_version
having abs(sum(image_share_pct) - 100) > 0.1
