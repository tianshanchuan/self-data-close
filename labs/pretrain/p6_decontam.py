"""第 6 步：评测集去污染——按"覆盖率"判断训练文档是否和评测集 / 固定验证集重复。

为什么不用"命中 13-gram 的个数"：一段 100 词的页脚就能切出约 88 个 13-gram，同站点的两篇文章只要共用页脚、免责声明、
隐私政策，命中数就很高，但内容并不重复（第一版抽检里前 20 篇几乎都是这种情况）。
覆盖率口径：对每一对 (训练文档 d, 目标样本 v)，v 可以是评测题或验证集文档：
  cov_target = |13gram(d) ∩ 13gram(v)| / |13gram(v)|   目标样本有多大比例出现在训练文档里（题目被"抄"了多少）
  cov_train  = |13gram(d) ∩ 13gram(v)| / |13gram(d)|   训练文档有多大比例来自目标样本（训练文档是不是转载）
  coverage   = max(cov_target, cov_train)，≥ --threshold（默认 0.5）才判为污染
页脚只占页面一小部分，两个比例都低，自然被排除；同一篇文章的转载、改版会覆盖大半，能被抓住。
样本太短（13-gram 少于 --min-grams 个）的不参与 cov_target，避免一句话的短题目被偶然撞上就判污染。

运行：python labs/pretrain/p6_decontam.py --fresh-exclude        （第一次用覆盖率口径：清掉旧口径的剔除名单）
      python labs/pretrain/p6_decontam.py                        （检查第 5 步全部方案）
      python labs/pretrain/p6_decontam.py --threshold 0.3        （更严格）
剔除流程：p6 判出污染 → 重跑 p5（自动剔除名单里的文档）→ 再跑 p6 确认为 0
"""
import argparse
import json
import os
import re
from collections import Counter, defaultdict  # Counter 计数；defaultdict 访问不存在的键时自动给默认值

import pandas as pd

import p_env as E

ap = argparse.ArgumentParser()
ap.add_argument("--recipe", default="all", help="检查第 5 步哪些方案，逗号分隔；all=全部")
ap.add_argument("--ngram", type=int, default=13)
ap.add_argument("--max-eval", type=int, default=3000, help="HellaSwag 最多取多少条")
ap.add_argument("--threshold", type=float, default=0.5, help="覆盖率 ≥ 该值判为污染")
ap.add_argument("--min-grams", type=int, default=5, help="目标样本至少有这么多个 13-gram，cov_target 才有效")
ap.add_argument("--fresh-exclude", action="store_true", help="清空之前累积的剔除名单（换判定口径后用）")
ap.add_argument("--review", type=int, default=20, help="review.md 里展示多少篇")
args = ap.parse_args()
norm = lambda t: re.sub(r"[^\w\s]", " ", t.lower()).split()  # 转小写、标点换成空格，再切成词列表


def grams(words, n):
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}  # 所有连续 n 个词组成的片段（集合）


from datasets import load_dataset


def load_eval(name):
    """下载一个公开评测集，返回样本文本列表（题干和选项拼成一段）。"""
    if name == "hellaswag":
        return [r["ctx"] + " " + " ".join(r["endings"]) for r in load_dataset("Rowan/hellaswag", split="validation").select(range(args.max_eval))]  # select 只取前 max_eval 条
    if name == "arc_easy":
        return [r["question"] + " " + " ".join(r["choices"]["text"]) for r in load_dataset("allenai/ai2_arc", "ARC-Easy", split="test")]
    try:
        ds = load_dataset("ybisk/piqa", split="validation")  # 新版 datasets 不再执行数据集自带的 piqa.py 脚本，这里通常会失败
    except Exception:  # noqa: BLE001
        ds = load_dataset("parquet", data_files={"validation": "hf://datasets/ybisk/piqa@refs/convert/parquet/plain_text/validation/*.parquet"}, split="validation")  # 改读 Hugging Face 自动转换的 parquet 分支
    return [r["goal"] + " " + r["sol1"] + " " + r["sol2"] for r in ds]


targets = []  # 目标样本：(评测集名, 样本编号, 13-gram 数, 文本前 300 字)
index = defaultdict(list)  # 倒排索引：13-gram → 包含它的目标样本序号列表
for name in ("hellaswag", "arc_easy", "piqa", "heldout_val"):
    try:
        texts = list(pd.read_parquet(os.path.join(E.STEP["01_raw"], "heldout_val.parquet")).text) if name == "heldout_val" else load_eval(name)  # 固定验证集读本地，其它从 Hugging Face 下载
    except Exception as e:  # noqa: BLE001 —— 某个评测集下载失败就跳过，不影响其它
        print(f"⚠ {name} 下载失败，本次跳过：{str(e)[:160]}")
        continue
    for k, s in enumerate(texts):
        g = grams(norm(s), args.ngram)
        tid = len(targets)  # 目标样本的全局序号
        targets.append((name, k, len(g), s[:300]))
        for x in g:
            index[x].append(tid)
    print(f"  {name}: {len(texts)} 条")
print(f"评测 13-gram 索引：{len(index):,} 个片段 · {len(targets):,} 个目标样本")

mix = E.STEP["05_mix"]
recipes = sorted(d for d in os.listdir(mix) if os.path.isfile(os.path.join(mix, d, "doc_ids.parquet"))) if args.recipe == "all" else args.recipe.split(",")  # all：取第 5 步所有方案目录
ids_by = {r: set(pd.read_parquet(os.path.join(mix, r, "doc_ids.parquet")).doc_id) for r in recipes}  # 方案 → 用到的文档 ID
union = set().union(*ids_by.values())  # 所有方案用到的文档合在一起，每篇只检查一次；* 把字典的值展开成多个参数
docs = E.read_docs("01_raw", ["doc_id", "text"])
docs = docs[docs.doc_id.isin(union)]
text_of = dict(zip(docs.doc_id, docs.text))  # doc_id → 正文

flag, weak = {}, 0  # flag：判为污染的文档 → 最严重的那一对信息
for doc_id, t in text_of.items():
    g = grams(norm(t), args.ngram)
    if not g:
        continue  # 不足 13 个词的文档没有 13-gram，跳过
    shared = Counter(tid for x in g if x in index for tid in index[x])  # 训练文档和每个目标样本共享多少个 13-gram；两层 for 的生成器展开
    best = None
    for tid, c in shared.items():
        name, k, n_t, _ = targets[tid]
        cov_t = c / n_t if n_t >= args.min_grams else 0.0  # 目标样本被覆盖的比例（太短的样本不算）
        cov_d = c / len(g)  # 训练文档被覆盖的比例
        cov = max(cov_t, cov_d)
        if best is None or cov > best["coverage"]:
            best = {"eval_name": name, "target_idx": k, "shared": c, "cov_target": round(cov_t, 3), "cov_train": round(cov_d, 3), "coverage": round(cov, 3), "tid": tid}
    if best and best["coverage"] >= args.threshold:
        flag[doc_id] = best
    elif best:
        weak += 1  # 有共享片段但覆盖率不够，多半是页脚、免责声明
print(f"检查 {len(text_of):,} 篇（{len(recipes)} 个方案合计）· 覆盖率 ≥ {args.threshold} 判为污染 {len(flag)} 篇 · 低覆盖的共享（不剔除）{weak} 篇\n")

out, exclude = E.STEP["06_decontam"], set()
names = list(dict.fromkeys(t[0] for t in targets))  # 去重且保持顺序的评测集名列表
for r in recipes:
    rows = [{"doc_id": d, **{k: v for k, v in flag[d].items() if k != "tid"}, "sample": text_of[d][:200]} for d in sorted(ids_by[r]) if d in flag]  # **{...} 把字典展开进行字典；去掉内部用的 tid
    h = pd.DataFrame(rows, columns=["doc_id", "eval_name", "target_idx", "shared", "cov_target", "cov_train", "coverage", "sample"])  # 固定列顺序
    rep = {"recipe": r, "ngram": args.ngram, "criterion": "coverage", "threshold": args.threshold, "min_grams": args.min_grams,
           "docs": len(ids_by[r]), "contaminated_docs": len(h), "by_eval": {k: int((h.eval_name == k).sum()) for k in names}}
    h.to_csv(os.path.join(out, f"{r}_contaminated.csv"), index=False)
    json.dump(rep, open(os.path.join(out, f"{r}_report.json"), "w"), ensure_ascii=False, indent=2)
    exclude |= set(h.doc_id)  # |= 集合并集
    print(f"{r:10s} 文档 {rep['docs']:6d} · 污染 {rep['contaminated_docs']:4d} · " + " ".join(f"{k}={v}" for k, v in rep["by_eval"].items()))

review = [f"# 去污染人工抽检（覆盖率口径，阈值 {args.threshold}）\n\n每节是一对 (训练文档, 目标样本)。cov_target = 目标样本被训练文档覆盖的比例；cov_train = 训练文档被目标样本覆盖的比例。\n两段正文讲的是同一件事 → 真重复，应剔除；只是页面边角相同 → 阈值太松，调高 --threshold。\n"]
for d in sorted(flag, key=lambda x: -flag[x]["coverage"])[: args.review]:  # 按覆盖率从高到低；-x 实现倒序
    f = flag[d]
    review.append(f"\n## {d} · {f['eval_name']}[{f['target_idx']}] · 覆盖率 {f['coverage']}（cov_target {f['cov_target']} · cov_train {f['cov_train']} · 共享 {f['shared']} 个 13-gram）\n\n"
                  f"训练文档前 300 字：\n\n```\n{text_of[d][:300]}\n```\n\n目标样本前 300 字：\n\n```\n{targets[f['tid']][3]}\n```\n")
if not flag:
    review.append("\n没有覆盖率超过阈值的文档。\n")
open(os.path.join(out, "review.md"), "w", encoding="utf-8").write("".join(review))

exc_path = os.path.join(out, "exclude_doc_ids.parquet")
old = set() if args.fresh_exclude or not os.path.isfile(exc_path) else set(pd.read_parquet(exc_path).doc_id)  # --fresh-exclude：丢掉旧名单重新开始
allx = old | exclude  # 累积：上一轮剔除的不会因为这轮没选中而被放回去
pd.DataFrame({"doc_id": sorted(allx)}).to_parquet(exc_path, index=False)
print(f"\n剔除名单 {exc_path}：本轮新增 {len(exclude - old)} 篇，累计 {len(allx)} 篇{'（已清空旧名单）' if args.fresh_exclude else ''} · 人工抽检：{out}/review.md")
if exclude:
    print("下一步：重跑第 5 步（自动剔除名单里的文档），再跑一次本脚本，确认所有方案的污染数为 0。")
