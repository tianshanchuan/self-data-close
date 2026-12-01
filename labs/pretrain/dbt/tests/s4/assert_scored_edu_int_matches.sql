-- 第 4 步：edu_int 必须等于 edu_score 取整后截到 [0, 5]，防止后处理写错；取整规则和 pandas 的 round 一致：正好 .5 时取最近的偶数（2.5→2、3.5→4），Trino 的 round 是 .5 进位，不能直接用
select doc_id, edu_score, edu_int
from {{ source('pretrain', 'docs_scored') }}
where edu_int <> greatest(0, least(5,
        case when edu_score - floor(edu_score) = 0.5  -- 正好在两个整数中间（3 位小数的 double 能精确表示 .5）
             then cast(floor(edu_score) as integer) + mod(cast(floor(edu_score) as integer), 2)  -- 下取整是奇数就加 1，偶数不变，结果总是偶数
             else cast(round(edu_score) as integer) end))  -- 其余情况两种规则结果相同
