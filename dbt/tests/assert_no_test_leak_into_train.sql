-- 同一版本里，一张图不能同时出现在 train/val 与 test（评测泄漏）
select dataset_node, dataset_version, image_id
from {{ source('iceberg_raw', 'dataset_manifest') }}
where {{ version_scope() }}
group by dataset_node, dataset_version, image_id
having count(distinct split) > 1
