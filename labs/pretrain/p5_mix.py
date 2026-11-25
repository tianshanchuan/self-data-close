"""第 5 步：配比方案 → 定量 token 的训练集（GPT-2 分词，写成 uint16 .bin）+ 数据卡片。

为了让第 7 步的对比公平，所有方案取"同样多的 token"（默认 2000 万），只改变数据来源和筛选方式：
  raw            第 1 步的原始文档（随机抽）
  heuristic      第 2 步启发式过滤后
  dedup          第 2+3 步：过滤 + 去重
  edu3           第 2+3+4 步：再加 edu ≥ 3
  mix_edu        分档配比：edu≥3 占 60%、edu=2 占 30%、edu≤1 占 10%（演示"质量分档配比"）
每个方案输出：out/05_mix/<方案>/train.bin、card.json（来源步骤、筛选条件、文档数、token 数、配比实际值、源数据指纹）

运行：python labs/pretrain/p5_mix.py --tokens 20000000
      python labs/pretrain/p5_mix.py --tokens 20000000 --recipes raw,dedup,edu3
"""
import argparse
import hashlib
import json
import os

import numpy as np
import pandas as pd
import tiktoken  # OpenAI 的分词库，这里用 GPT-2 词表

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--tokens", type=int, default=20_000_000)  # 每个方案的 token 预算；数字里的 _ 只是分隔符，等于 20000000
ap.add_argument("--recipes", default="raw,heuristic,dedup,edu3,mix_edu")
ap.add_argument("--seed", type=int, default=42)
args = ap.parse_args()
enc = tiktoken.get_encoding("gpt2")  # GPT-2 分词器，词表约 5 万
EOT = enc.eot_token  # "文档结束"符号的编号，拼接文档时插在两篇之间
VAL_SHA1 = set(pd.read_parquet(os.path.join(E.STEP["01_raw"], "heldout_val.parquet"), columns=["sha1"]).sha1)  # 固定验证集的正文指纹：每个方案都剔除和它完全相同的文档，防止泄漏（dbt 第 5 步断言会检查）
EXC_PATH = os.path.join(E.STEP["06_decontam"], "exclude_doc_ids.parquet")  # 第 6 步判为污染的文档名单
EXCLUDE = set(pd.read_parquet(EXC_PATH).doc_id) if os.path.isfile(EXC_PATH) else set()  # 没跑过第 6 步时为空集合
if EXCLUDE:
    print(f"剔除第 6 步判为污染的文档 {len(EXCLUDE)} 篇")


def take(df, n_tokens, seed, tag):
    """随机打乱后逐篇累加，直到 token 数够为止；返回 (token 数组, 用到的 doc_id)。"""
    df = df[~df.sha1.isin(VAL_SHA1) & ~df.doc_id.isin(EXCLUDE)].sample(frac=1, random_state=seed)  # 先剔除和验证集正文完全相同的、以及第 6 步判为污染的文档（~ 取反），再随机打乱（frac=1 抽取全部行）
    out, ids, total = [], [], 0
    for doc_id, t in zip(df.doc_id, df.text):
        x = enc.encode_ordinary(t) + [EOT]  # encode_ordinary 把文本转成 token 编号（不解析特殊符号）；末尾加文档结束符
        out.append(x)
        ids.append(doc_id)
        total += len(x)
        if total >= n_tokens:
            break
    if total < n_tokens:
        print(f"  ⚠ {tag} 可用 token 只有 {total:,}，不足 {n_tokens:,}（数据池太小，增大第 1 步 --n）")  # :, 加千分位逗号
    return np.concatenate(out)[:n_tokens].astype(np.uint16), ids  # 拼成一个长数组并截到正好 n_tokens；uint16 能存 0–65535，够放 GPT-2 词表，比 int64 省 4 倍空间


raw = E.read_docs("01_raw")
filt = E.read_docs("02_filtered")
dd = E.read_docs("03_dedup")
sc = E.read_docs("04_scored")
pools = {  # 方案名 → (说明, 文档池)
    "raw": ("01_raw 随机", raw),
    "heuristic": ("02 启发式过滤后", filt[filt.kept]),
    "dedup": ("02+03 过滤+去重", dd[dd.kept]),
    "edu3": ("02+03+04 edu≥3", sc[sc.kept & (sc.edu_int >= 3)]),
}
for name in args.recipes.split(","):  # "raw,dedup" → ["raw", "dedup"]
    d = os.path.join(E.STEP["05_mix"], name)
    os.makedirs(d, exist_ok=True)
    if name == "mix_edu":  # 分档配比：每档按比例分配 token，最后拼在一起
        base = sc[sc.kept]
        buckets = (("edu>=3", base.edu_int >= 3, 0.6), ("edu=2", base.edu_int == 2, 0.3), ("edu<=1", base.edu_int <= 1, 0.1))  # 每档：(名字, 筛选条件, 占比)
        got = {tag: len(take(base[cond], int(args.tokens * share), args.seed, tag)[0]) for tag, cond, share in buckets}  # 第一遍：每档按目标量取，看各档实际够不够
        scale = min(1.0, *(got[tag] / (args.tokens * share) for tag, _, share in buckets))  # 最紧缺那一档能满足的比例；* 把生成器展开成 min 的多个参数
        if scale < 1:
            print(f"  ⚠ mix_edu：最紧缺的档只够目标的 {scale:.1%}，整体按比例缩到 {int(args.tokens * scale):,} token，保持 60/30/10 不变")
        parts, ids, actual, target = [], [], {}, {}
        for tag, cond, share in buckets:  # 第二遍：按缩放后的总量取（同一个种子，取到的是第一遍的前缀）
            x, i = take(base[cond], int(args.tokens * scale * share), args.seed, tag)
            parts.append(x)
            ids += i  # 列表 += 列表 等于 extend，把这一档的文档 ID 追加进去
            actual[tag] = len(x)
            target[tag] = share  # 记下目标比例，写进数据卡片供 dbt 核对偏差
        arr = np.concatenate(parts)
        desc = "分档配比 60/30/10"
        mix = {k: round(v / len(arr), 3) for k, v in actual.items()}  # 实际配比 = 各档 token 数 / 总 token 数
    else:
        desc, pool = pools[name]
        arr, ids = take(pool, args.tokens, args.seed, name)
        mix, target = None, None
    arr.tofile(os.path.join(d, "train.bin"))  # tofile 把数组的原始字节直接写进文件，第 7 步用 np.memmap 读回
    card = {"recipe": name, "description": desc, "tokens": int(len(arr)), "docs": len(ids), "seed": args.seed,
            "tokenizer": "gpt2", "mix_actual": mix, "mix_target": target, "doc_ids_sha1": hashlib.sha1(",".join(sorted(ids)).encode()).hexdigest()[:16]}  # 文档 ID 排序后拼接再哈希，作为这份训练集的指纹
    json.dump(card, open(os.path.join(d, "card.json"), "w"), ensure_ascii=False, indent=2)  # ensure_ascii=False 让中文原样保存；indent=2 缩进便于阅读
    pd.Series(ids, name="doc_id").to_frame().to_parquet(os.path.join(d, "doc_ids.parquet"), index=False)  # 保存用到的文档 ID，第 6 步去污染要用
    print(f"{name:10s} {desc:18s} 文档 {len(ids):6d} · token {len(arr):,} · 指纹 {card['doc_ids_sha1']}")

cards = [json.load(open(os.path.join(E.STEP["05_mix"], n, "card.json"))) for n in args.recipes.split(",")]
low = min(c["tokens"] for c in cards)
if low < args.tokens:  # 有方案没取够：第 7 步要求 token 数相同，给出能让所有方案都满足的预算
    print(f"\n⚠ 有方案的 token 不足 {args.tokens:,}，不满足第 7 步的公平对比条件（dbt 的 assert_mix_equal_tokens 会失败）。")
    print(f"  所有方案都能满足的最大预算约为 {low:,}：python labs/pretrain/p5_mix.py --tokens {low // 1_000_000 * 1_000_000}")  # // 向下取整到百万
val = pd.read_parquet(os.path.join(E.STEP["01_raw"], "heldout_val.parquet"))  # 固定验证集也提前分词，第 7 步统一使用
v = np.concatenate([enc.encode_ordinary(t) + [EOT] for t in val.text]).astype(np.uint16)
v.tofile(os.path.join(E.STEP["05_mix"], "val.bin"))
print(f"固定验证集：{len(val)} 篇 · {len(v):,} token")
