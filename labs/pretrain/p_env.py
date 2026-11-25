"""预训练数据练习的公共配置。湖仓读写（写 Iceberg、查 Trino、跑 spark-sql）复用环视练习的 lab_env。

目录约定：所有中间结果写 out/，一步一个子目录：
  out/01_raw/        原始文档（parquet 分片）
  out/02_filtered/   启发式过滤结果 + 每条规则的命中
  out/03_dedup/      去重结果 + 重复簇
  out/04_scored/     语言 + 质量分
  out/05_mix/        各配比方案的训练集（token 化后的 .bin）
  out/06_decontam/   去污染报告
  out/07_ablation/   小模型训练与对比
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))  # 本文件所在目录 labs/pretrain；__file__ 是当前脚本的路径
sys.path.insert(0, os.path.join(HERE, "..", "surround"))  # 把 labs/surround 放到模块搜索路径最前面，下一行才能 import lab_env
import lab_env as _L  # noqa: E402 —— 复用环视练习的公共模块；noqa 让检查工具忽略"import 不在文件开头"的提示

trino, trino_df, spark_sql, to_iceberg, to_iceberg_many, cfg = _L.trino, _L.trino_df, _L.spark_sql, _L.to_iceberg, _L.to_iceberg_many, _L.cfg  # 多重赋值：取出常用函数，其它脚本直接用 E.trino(...)
OUT = cfg("PRE_OUT", os.path.join(HERE, "out"))  # 输出根目录：环境变量 PRE_OUT 优先，默认 labs/pretrain/out
STEP = {k: os.path.join(OUT, k) for k in ("01_raw", "02_filtered", "03_dedup", "04_scored", "05_mix", "06_decontam", "07_ablation")}  # 字典推导式：步骤名 → 该步的输出目录
for d in STEP.values():
    os.makedirs(d, exist_ok=True)  # exist_ok=True：目录已存在也不报错
PROXY = cfg("HTTPS_PROXY", "")  # .env 里的代理，下载 Hugging Face 数据和模型时用
if PROXY:
    os.environ.setdefault("HTTPS_PROXY", PROXY)  # setdefault：环境变量没设置时才写入，不覆盖你手动 export 的值
    os.environ.setdefault("HTTP_PROXY", PROXY)


def read_docs(step, cols=None):
    """读某一步输出的全部 parquet 分片，合成一个 pandas DataFrame。"""
    import glob  # 按通配符查找文件

    import pandas as pd

    files = sorted(glob.glob(os.path.join(STEP[step], "docs-*.parquet")))  # 找到这一步的所有分片，sorted 保证顺序固定
    if not files:
        raise SystemExit(f"{STEP[step]} 里没有 docs-*.parquet，先运行上一步")  # SystemExit：打印信息后结束脚本，不显示长长的报错堆栈
    return pd.concat([pd.read_parquet(f, columns=cols) for f in files], ignore_index=True)  # 逐个读分片再上下拼接；columns 只读指定列省内存；ignore_index 让行号重新从 0 编


def write_docs(df, step, shard_rows=20000):
    """按行数切成多个 parquet 分片写出（大表不要写成一个巨大的文件）。"""
    import glob

    for f in glob.glob(os.path.join(STEP[step], "docs-*.parquet")):
        os.remove(f)  # 先删旧分片，避免上次运行多出来的分片混进本次结果
    for i in range(0, len(df), shard_rows):  # range(起点, 终点, 步长)：i 依次为 0、20000、40000 ...
        df.iloc[i:i + shard_rows].to_parquet(os.path.join(STEP[step], f"docs-{i // shard_rows:04d}.parquet"), index=False)  # iloc 按行号切片；// 整除；:04d 补零到 4 位（docs-0000）；index=False 不写行号
    print(f"写出 {len(df)} 篇 → {STEP[step]}（{(len(df) + shard_rows - 1) // shard_rows} 个分片）")  # (n + k - 1) // k 是向上取整的写法


def stats_to_iceberg(df, table):
    """只把统计/元数据列入湖（不带正文），便于用 DBeaver 做分析。"""
    keep = [c for c in df.columns if c != "text"]  # 列表推导式：除正文 text 以外的所有列（正文太大，不进表）
    to_iceberg(df[keep].copy(), table)  # copy() 复制一份再处理，不改动原 DataFrame
