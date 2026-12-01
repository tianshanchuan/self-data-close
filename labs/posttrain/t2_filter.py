"""第 2 步：规则过滤——指令数据特有的"坏样本"。

和预训练的启发式过滤不同，这里查的是对话本身的问题：
  r_empty         指令或回答几乎为空
  r_too_long      总长度超过训练窗口，截断后回答不完整
  r_role_order    角色顺序不对（不是用户先说、用户和助手交替）
  r_template_leak 正文里残留了别的模型的对话模板标记
  r_refusal       回答是套话式拒答（"As an AI language model..."），学了会让模型变得过度拒答
  r_truncated     回答被截断（代码块没闭合、句子没说完）
  r_repetition    回答里大量重复的行
  r_non_english   主要不是英文（本练习只做英文）
  r_echo          回答只是把指令复述一遍
另外一条"修复"而不是"删除"的规则：回答里的邮箱、电话号码替换成 <EMAIL>、<PHONE>，记 has_pii。
按顺序判断，removed_by 记第一个命中的规则；漏斗、抽检和预训练第 2 步的做法相同。

运行：python labs/posttrain/t2_filter.py
"""
import argparse
import json
import os
import re

import pandas as pd

import t_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--max-chars", type=int, default=8000, help="整段对话的最大字符数（约 2000 token）")
ap.add_argument("--samples", type=int, default=5, help="review.md 里每条规则展示几条")
args = ap.parse_args()

REFUSAL = re.compile(r"as an ai language model|as an ai,? i (?:cannot|can't|don't)|i'm sorry,? but i (?:cannot|can't)|i am unable to (?:provide|assist)|i cannot fulfill", re.I)  # re.I 忽略大小写
TEMPLATE = re.compile(r"<\|im_start\|>|<\|im_end\|>|<\|endoftext\|>|\[INST\]|### (?:Instruction|Response):|<s>|</s>")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"(?<!\d)(?:\+?\d{1,2}[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)")  # (?<!\d) 前面不是数字；北美格式电话
END_OK = tuple(".!?。！？)]}\"'`*:>|")  # 正常结尾的字符


def dup_line_ratio(t):
    ls = [x.strip() for x in t.split("\n") if x.strip()]
    return 0.0 if len(ls) < 5 else 1 - len(set(ls)) / len(ls)  # 少于 5 行不判断；重复行占比


def ascii_ratio(t):
    letters = [c for c in t if c.isalpha()]
    return 1.0 if not letters else sum(c.isascii() for c in letters) / len(letters)  # 字母里 ASCII 字母的占比


def rules(m):
    asst = [x["content"] for x in m if x["role"] == "assistant"]
    user = [x["content"] for x in m if x["role"] == "user"]
    roles = [x["role"] for x in m if x["role"] != "system"]
    last = asst[-1] if asst else ""
    allt = " ".join(x["content"] for x in m)
    p0 = user[0] if user else ""
    return {
        "r_empty": len(p0.strip()) < 3 or any(len(a.strip()) < 5 for a in asst) or not asst,
        "r_too_long": len(allt) > args.max_chars,
        "r_role_order": not roles or roles[0] != "user" or any(roles[k] == roles[k + 1] for k in range(len(roles) - 1)) or roles[-1] != "assistant",  # 必须用户开头、交替、助手结尾
        "r_template_leak": bool(TEMPLATE.search(allt)),
        "r_refusal": any(REFUSAL.search(a) for a in asst),
        "r_truncated": any(a.count("```") % 2 == 1 for a in asst) or (len(last) > 200 and not last.rstrip().endswith(END_OK)),  # 代码块标记是奇数个 = 没闭合
        "r_repetition": any(dup_line_ratio(a) > 0.3 for a in asst),
        "r_non_english": ascii_ratio(allt) < 0.9,
        "r_echo": bool(asst) and E.norm(asst[0]) != "" and (E.norm(asst[0]) == E.norm(p0) or E.norm(p0).startswith(E.norm(asst[0]))),  # 回答和指令相同，或只是指令的开头
    }


RULES = ["r_empty", "r_too_long", "r_role_order", "r_template_leak", "r_refusal", "r_truncated", "r_repetition", "r_non_english", "r_echo"]
df = E.read("01_raw")
flags = pd.DataFrame([rules(E.msgs(s)) for s in df.messages])
df = pd.concat([df, flags], axis=1)  # axis=1 左右拼接
df["removed_by"] = [next((r for r in RULES if row[r]), None) for _, row in flags.iterrows()]  # 第一个命中的规则；都没命中为 None
df["kept"] = df.removed_by.isna()


def mask(m):
    hit = False
    for x in m:
        if x["role"] == "assistant":
            new = PHONE.sub("<PHONE>", EMAIL.sub("<EMAIL>", x["content"]))  # 先替换邮箱再替换电话
            hit |= new != x["content"]  # |= 只要有一处改动就记为 True
            x["content"] = new
    return json.dumps(m, ensure_ascii=False), hit


fixed = [mask(E.msgs(s)) for s in df.messages]
df["messages"] = [a for a, _ in fixed]
df["has_pii"] = [b for _, b in fixed]
df["response"] = [next((x["content"] for x in E.msgs(s) if x["role"] == "assistant"), "") for s in df.messages]  # 回答列同步成脱敏后的内容

n, rest, fun = len(df), len(df), []
for r in RULES:
    k = int((df.removed_by == r).sum())  # 按顺序归因：这条规则实际删掉的
    rest -= k
    fun.append({"rule": r, "standalone_hit": int(df[r].sum()), "removed_in_funnel": k, "remaining": rest})  # standalone_hit：单独看这条规则会命中多少
fun = pd.DataFrame(fun)
fun.to_csv(E.path("02_filtered", "funnel.csv"), index=False)
print(fun.to_string(index=False))
print(f"\n保留 {int(df.kept.sum())}/{n}（{df.kept.mean():.1%}）· 脱敏 {int(df.has_pii.sum())} 条 · 各来源保留率：", df.groupby("source").kept.mean().round(3).to_dict())

rv = ["# 规则过滤人工抽检\n\n每条规则随机看几条被删的样本：删得对不对？误删多就收紧规则。\n"]
for r in RULES:
    s = df[df.removed_by == r]
    rv.append(f"\n## {r} · 删掉 {len(s)} 条\n")
    for _, x in s.sample(min(args.samples, len(s)), random_state=0).iterrows():  # 最多抽 samples 条，random_state 固定抽样结果
        rv.append(f"\n**{x.conv_id}**\n\n```\n用户：{x.prompt[:300]}\n助手：{x.response[-300:]}\n```\n")  # 回答看结尾，截断、拒答多在结尾体现
open(E.path("02_filtered", "review.md"), "w", encoding="utf-8").write("".join(rv))
E.write(df, "02_filtered")
print(f"漏斗：{E.path('02_filtered', 'funnel.csv')} · 抽检：{E.path('02_filtered', 'review.md')}")
