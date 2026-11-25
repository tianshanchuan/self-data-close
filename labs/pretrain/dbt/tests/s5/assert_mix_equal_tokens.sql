-- 第 5 步：所有配比方案的 token 数必须相同——这是第 7 步"只换数据"对比公平的前提
select min(tokens) as min_tokens, max(tokens) as max_tokens, count(*) as recipes
from {{ source('pretrain', 'mix_cards') }}
having min(tokens) <> max(tokens)
