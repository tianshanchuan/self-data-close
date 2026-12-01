-- 第 8 步：补进来的对话奖励分分位数都不低于 0.5（脚本默认阈值）
select conv_id, rm_pct from {{ source('posttrain', 'loop_extra') }} where rm_pct < 0.5
