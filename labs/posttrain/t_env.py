"""后训练数据练习（项目 B）的公共配置。湖仓读写复用环视练习的 lab_env，和预训练练习的 p_env 是同一套写法。

目录约定：所有中间结果写 out/，一步一个子目录：
  out/01_raw/       统一格式的对话池 + 固定评测集（dev / test）+ 公开评测题
  out/02_filtered/  规则过滤结果 + 每条规则的命中
  out/03_dedup/     指令去重结果 + 重复簇
  out/04_scored/    奖励模型分 + 主题簇 + 复杂度
  out/05_select/    各选数方案的训练集（jsonl）和数据卡片
  out/06_decontam/  去污染报告
  out/07_sft/       LoRA 微调、生成评测与对比
  out/08_loop/      坏例分析与定向补数（闭环）
  out/09_pref/      偏好数据质检
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))  # 本文件所在目录 labs/posttrain
sys.path.insert(0, os.path.join(HERE, "..", "surround"))  # 把 labs/surround 放到模块搜索路径最前面，下一行才能 import lab_env
import lab_env as _L  # noqa: E402 —— 复用环视练习的公共模块

trino, trino_df, to_iceberg, to_iceberg_many, cfg = _L.trino, _L.trino_df, _L.to_iceberg, _L.to_iceberg_many, _L.cfg  # 取出常用函数，其它脚本直接用 E.trino(...)
OUT = cfg("POST_OUT", os.path.join(HERE, "out"))  # 输出根目录：环境变量 POST_OUT 优先
STEP = {k: os.path.join(OUT, k) for k in ("01_raw", "02_filtered", "03_dedup", "04_scored", "05_select", "06_decontam", "07_sft", "08_loop", "09_pref")}  # 步骤名 → 输出目录
for d in STEP.values():
    os.makedirs(d, exist_ok=True)
PROXY = cfg("HTTPS_PROXY", "")
if PROXY:
    os.environ.setdefault("HTTPS_PROXY", PROXY)  # 没手动 export 时才写入
    os.environ.setdefault("HTTP_PROXY", PROXY)

BASE_MODEL = cfg("POST_BASE", "Qwen/Qwen2.5-0.5B")  # 被微调的基座模型：0.5B，Mac 上 LoRA 能跑
RM_SELECT = cfg("POST_RM_SELECT", "OpenAssistant/reward-model-deberta-v3-base")  # 选数用的奖励模型（第 4 步）
RM_EVAL = cfg("POST_RM_EVAL", "OpenAssistant/reward-model-deberta-v3-large-v2")  # 评测用的奖励模型（第 7 步）：故意和选数用的不同，减少"用同一把尺子既选又考"的偏差
EMB_MODEL = cfg("POST_EMB", "sentence-transformers/all-MiniLM-L6-v2")  # 句向量模型：给指令分主题簇


def path(step, name):
    return os.path.join(STEP[step], name)


def read(step, name="convs.parquet"):
    import pandas as pd

    p = path(step, name)
    if not os.path.isfile(p):
        raise SystemExit(f"{p} 不存在，先运行上一步")  # SystemExit：打印信息后结束，不显示报错堆栈
    return pd.read_parquet(p)


def write(df, step, name="convs.parquet"):
    df.to_parquet(path(step, name), index=False)
    print(f"写出 {len(df)} 行 → {path(step, name)}")


def norm(t):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(t).lower())).strip()  # 小写 → 标点换空格 → 连续空白合成一个


def sha1(t):
    return hashlib.sha1(t.encode("utf-8")).hexdigest()


def grams(words, n):
    return {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}  # 连续 n 个词组成的片段集合


def msgs(s):
    return json.loads(s) if isinstance(s, str) else list(s)  # messages 列存成 JSON 字符串，用时解析成 [{"role","content"}, ...]


def device():
    import torch

    return "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"  # Mac 优先用 MPS
