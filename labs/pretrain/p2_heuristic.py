"""第 2 步：启发式质量过滤 + 过滤漏斗。

规则参考公开做法（Gopher / C4 / FineWeb 技术报告），每条规则单独算一列"是否命中"，便于：
  ① 统计每条规则的独立命中率；② 按固定顺序算漏斗（每一步再去掉多少）；③ 每条规则抽样被删文档，人工检查误删。

规则（阈值都是参数，可调）：
  gopher_words      词数不在 [50, 100000]
  gopher_mean_len   平均词长不在 [3, 10]
  gopher_symbol     "#"或"..."与词数之比 > 0.1
  gopher_bullet     以项目符号开头的行 > 90%
  gopher_ellipsis   以省略号结尾的行 > 30%
  gopher_alpha      含字母的词 < 80%
  gopher_stopwords  英文停用词（the/be/to/of/and/that/have/with）少于 2 个
  rep_dup_line      重复行占行数比例 > 30%
  rep_top_2gram     最常见 2-gram 字符占比 > 20%
  c4_terminal       以句末标点结尾的行 < 一半（C4 的"行要以标点结尾"放宽版）
  c4_lorem / c4_curly   含 lorem ipsum / 含 "{"（代码、模板残留）
  fw_short_lines    短行（< 30 字符）占比 > 67%（FineWeb 自定义规则）

运行：python labs/pretrain/p2_heuristic.py
      python labs/pretrain/p2_heuristic.py --sample 5     （每条规则抽 5 篇被删文档写进 review.md）
"""
import argparse
import os
import re  # 正则表达式
from collections import Counter  # 计数器：统计每个元素出现几次

import pandas as pd

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--sample", type=int, default=3, help="每条规则抽样多少篇被删文档供人工检查")
ap.add_argument("--to-iceberg", action="store_true")
args = ap.parse_args()

STOP = {"the", "be", "to", "of", "and", "that", "have", "with"}  # 集合 set：判断"在不在里面"比列表快
WORD = re.compile(r"\w+", re.UNICODE)  # 预编译正则：\w+ 匹配连续的字母/数字/下划线，即"一个词"；r"..." 是原始字符串，反斜杠不转义
BULLET = re.compile(r"^\s*[•\-\*–·]")  # ^ 行首，\s* 任意个空白，[...] 任意一个项目符号
TERMINAL = (".", "!", "?", '"', "'", "”", "’")  # 元组：句末标点；str.endswith 可以一次传入多个候选


def features(text):
    """算一篇文档的全部特征，返回 dict。"""
    words = WORD.findall(text)  # 找出所有词，返回列表
    n = max(1, len(words))  # 至少为 1，防止后面除以 0
    lines = [l for l in text.split("\n") if l.strip()]  # 按换行切分，strip() 去掉首尾空白后为空的行丢掉
    nl = max(1, len(lines))
    low = [w.lower() for w in words]  # 统一转小写再比较
    bigrams = Counter(zip(low, low[1:]))  # zip(词表, 错开一位的词表) 得到相邻词对，Counter 统计每对出现几次
    top2 = bigrams.most_common(1)  # 出现最多的那一对，格式 [((词1, 词2), 次数)]
    top2_chars = (len(top2[0][0][0]) + len(top2[0][0][1])) * top2[0][1] if top2 else 0  # 这对词的字符数 × 出现次数；文章太短没有词对时记 0
    return {
        "n_words": len(words),
        "mean_word_len": sum(map(len, words)) / n,  # map(len, words) 对每个词求长度
        "symbol_ratio": (text.count("#") + text.count("...") + text.count("…")) / n,  # str.count 统计子串出现次数
        "bullet_ratio": sum(bool(BULLET.match(l)) for l in lines) / nl,  # 对生成器求和：True 算 1、False 算 0，得到项目符号行的数量
        "ellipsis_ratio": sum(l.rstrip().endswith(("...", "…")) for l in lines) / nl,  # rstrip 去掉行尾空白再判断结尾
        "alpha_ratio": sum(any(c.isalpha() for c in w) for w in words) / n,  # any：词里只要有一个字母就算
        "stopwords": len(STOP & set(low)),  # & 是集合交集：文中出现了几个停用词
        "dup_line_ratio": 1 - len(set(lines)) / nl,  # set 去重后行数减少的比例 = 重复行占比
        "top2gram_ratio": top2_chars / max(1, sum(map(len, words))),
        "terminal_ratio": sum(l.rstrip().endswith(TERMINAL) for l in lines) / nl,
        "short_line_ratio": sum(len(l) < 30 for l in lines) / nl,
        "has_lorem": "lorem ipsum" in text.lower(),  # in 判断子串是否存在
        "has_curly": "{" in text,
    }


RULES = [  # 规则表：(名字, 判定函数)，函数返回 True 表示该删；列表顺序就是漏斗顺序，便宜、命中多的放前面
    ("gopher_words", lambda f: not (50 <= f["n_words"] <= 100000)),  # lambda 是匿名小函数，f 是一篇文档的特征字典；a <= x <= b 是链式比较
    ("gopher_mean_len", lambda f: not (3 <= f["mean_word_len"] <= 10)),
    ("gopher_symbol", lambda f: f["symbol_ratio"] > 0.1),
    ("gopher_bullet", lambda f: f["bullet_ratio"] > 0.9),
    ("gopher_ellipsis", lambda f: f["ellipsis_ratio"] > 0.3),
    ("gopher_alpha", lambda f: f["alpha_ratio"] < 0.8),
    ("gopher_stopwords", lambda f: f["stopwords"] < 2),
    ("rep_dup_line", lambda f: f["dup_line_ratio"] > 0.3),
    ("rep_top_2gram", lambda f: f["top2gram_ratio"] > 0.2),
    ("c4_terminal", lambda f: f["terminal_ratio"] < 0.5),
    ("c4_lorem", lambda f: f["has_lorem"]),
    ("c4_curly", lambda f: f["has_curly"]),
    ("fw_short_lines", lambda f: f["short_line_ratio"] > 0.67),
]

df = E.read_docs("01_raw")
feat = pd.DataFrame([features(t) for t in df.text])  # 每篇算一遍特征组成特征表，行顺序和 df 一致
for name, fn in RULES:
    df["hit_" + name] = [fn(f) for f in feat.to_dict("records")]  # to_dict("records") 把每行转成字典，交给规则函数判断
df = pd.concat([df, feat.add_prefix("f_")], axis=1)  # axis=1 左右拼接；add_prefix 给特征列名加 f_ 前缀，避免和已有列重名

rows, alive = [], pd.Series(True, index=df.index)  # alive：漏斗里目前还保留的文档，初始全为 True
first_hit = pd.Series("", index=df.index)  # 记录每篇文档在漏斗里是被哪条规则删掉的
for name, _ in RULES:  # _ 表示这个值用不到
    hit = df["hit_" + name]
    newly = alive & hit  # & 是逐行"与"：还保留着、又命中这条规则 = 这一步新删掉的
    first_hit[newly] = name  # 布尔索引：只给 newly 为 True 的行赋值
    rows.append({"rule": name, "standalone_hit": hit.mean(), "removed_in_funnel": int(newly.sum()),  # 布尔列的 mean 是 True 的比例，sum 是 True 的个数
                 "chars_removed": int(df.loc[newly, "n_chars"].sum()), "remaining": int((alive & ~hit).sum())})  # loc[行条件, 列名] 取子集；~ 是逐行取反
    alive &= ~hit  # 去掉命中的文档，进入下一条规则
funnel = pd.DataFrame(rows)
df["kept"] = alive
df["removed_by"] = first_hit
print(funnel.assign(standalone_hit=lambda d: (d.standalone_hit * 100).round(1).astype(str) + "%").to_string(index=False))  # assign 返回替换了这一列的副本，只为显示成百分比；to_string 打印完整表格
print(f"\n保留 {int(alive.sum())}/{len(df)} 篇（{alive.mean():.1%}），字符保留 {df.loc[alive, 'n_chars'].sum() / df.n_chars.sum():.1%}")  # :.1% 显示成保留 1 位小数的百分比

review = ["# 启发式过滤人工抽检\n", "每条规则抽样被删文档（截前 600 字符）。看它们是不是真的该删：误删多的规则要放宽阈值。\n"]  # 抽检报告：先放标题，后面逐条规则追加
for name, _ in RULES:
    s = df[df.removed_by == name].sample(min(args.sample, int((df.removed_by == name).sum())), random_state=0)  # sample 随机抽 n 行，n 不能超过实际行数；random_state 固定种子，每次抽到同样的文档
    review.append(f"\n## {name}（漏斗中删除 {int((df.removed_by == name).sum())} 篇）\n")
    for r in s.itertuples():  # itertuples 逐行遍历，每行是具名元组，可以用 r.doc_id 取值
        review.append(f"\n**{r.doc_id}** · {r.domain} · {r.n_chars} 字符\n\n```\n{r.text[:600]}\n```\n")  # [:600] 取前 600 个字符
open(os.path.join(E.STEP["02_filtered"], "review.md"), "w", encoding="utf-8").write("".join(review))  # "".join 把字符串列表拼成一个长字符串
funnel.to_csv(os.path.join(E.STEP["02_filtered"], "funnel.csv"), index=False)
E.write_docs(df, "02_filtered")
print(f"漏斗：{E.STEP['02_filtered']}/funnel.csv · 抽检：{E.STEP['02_filtered']}/review.md")
if args.to_iceberg:
    E.stats_to_iceberg(df, "pretrain.docs_filtered")
