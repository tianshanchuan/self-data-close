-- 第 5 步：每个方案的 token 数必须达到所有方案中的最大值——某个方案"数据池不够、被迫少取"时在这里暴露，并给出差额
select recipe, tokens, max_tokens, max_tokens - tokens as short_by
from (select recipe, tokens, max(tokens) over () as max_tokens from {{ source('pretrain', 'mix_cards') }}) t
where tokens < max_tokens
