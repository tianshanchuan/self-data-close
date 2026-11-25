"""第 4 步（PySpark 版）：和 p4_score.py 做同样的事、输出相同的列，用 Spark 本地模式并行。

结构和企业集群上的写法一致，只是这里 master 是 local[N]（一台机器上 N 个并行任务）：
  ① 语言识别（CPU）：repartition 成 --workers 个分区，mapInPandas 让每个分区加载一次 fastText、按批识别 → 多核并行
  ② 质量打分（GPU）：coalesce 成 --score-partitions 个分区（默认 1），同样用 mapInPandas，每个分区加载一次模型；
     分区内按长度排序再分批（和单机并行版相同的提速技巧）。默认只开 1 个分区是因为 Mac 只有一块 GPU，
     多个 Python 工作进程同时占用 MPS 会抢显存、反而变慢——这正是"单机上 Spark 不如专用写法"的原因
  ③ Spark 结果先写到临时目录，再转成和其它步骤一样的 docs-*.parquet 分片，第 5 步无需改动
与原版的区别：--limit 按 doc_id 排序后取前 N 篇（Spark 读多个文件时不保证原始顺序），所以小样本时和原版选中的文档不同；全量运行时结果一致。

运行（需要 JDK 17：brew install openjdk@17，并设置 JAVA_HOME）：
  python labs/pretrain/p4_score_spark.py --limit 20000 --workers 6
  python labs/pretrain/p4_score_spark.py --workers 6 --to-iceberg
  python labs/pretrain/p4_score_spark.py --limit 20000 --device cpu --score-partitions 4   （不用 GPU，CPU 上多分区打分，可对比）
运行期间打开 http://localhost:4040 查看 Spark UI：两个阶段的任务数、每个任务耗时。
"""
import argparse
import glob
import os
import shutil
import sys
import time
import urllib.request

LID_URL = "https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin"
CLF = "HuggingFaceFW/fineweb-edu-classifier"


def make_lang_fn(lid_path):
    """返回给 mapInPandas 用的函数。用闭包把模型路径带进去，工作进程里不需要 import p_env。"""

    def lang_fn(batches):  # batches：这个分区的数据，按 Arrow 批次切成多个 pandas DataFrame 依次传入（迭代器）
        import fasttext  # 在工作进程里导入，driver 进程不加载模型

        model = fasttext.load_model(lid_path)  # 每个分区只加载一次，然后处理这个分区的所有批次
        for pdf in batches:  # pdf 是一个普通的 pandas DataFrame
            texts = [t.replace("\n", " ")[:2000] for t in pdf["text"]]  # fastText 要求单行输入
            try:
                labels, probs = model.predict(texts, k=1)
            except ValueError:  # fasttext 0.9 与 numpy 2 不兼容时报 "Unable to avoid copy"，改调底层接口
                labels, probs = model.f.multilinePredict(texts, 1, 0.0, "strict")
            pdf["lang"] = [l[0].replace("__label__", "") for l in labels]
            pdf["lang_score"] = [float(p[0]) for p in probs]
            yield pdf  # yield：每处理完一批就交还给 Spark，不需要把整个分区攒在内存里

    return lang_fn


def make_score_fn(device, batch, fp16):
    """返回打分用的 mapInPandas 函数：分区内按长度排序分批，推理后按原顺序写回。"""

    def score_fn(batches):
        import numpy as np
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        dev = device if device != "mps" or torch.backends.mps.is_available() else "cpu"  # 请求 mps 但不可用时退回 cpu
        tok = AutoTokenizer.from_pretrained(CLF)
        model = AutoModelForSequenceClassification.from_pretrained(CLF).to(dev).eval()
        if fp16:
            model = model.half()
        for pdf in batches:
            texts = list(pdf["text"])
            out = np.zeros(len(texts), dtype=np.float32)
            order = sorted(range(len(texts)), key=lambda j: len(texts[j]))  # 按长度排序，同批长度接近、padding 少
            with torch.no_grad():
                for i in range(0, len(order), batch):
                    idx = order[i:i + batch]
                    enc = tok([texts[j] for j in idx], truncation=True, max_length=512, padding=True, return_tensors="pt").to(dev)
                    out[idx] = model(**enc).logits.squeeze(-1).float().cpu().numpy()  # 花式索引按原位置写回，抵消排序造成的乱序
            pdf["edu_score"] = out.round(3).astype("float64")
            yield pdf

    return score_fn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="按 doc_id 排序取前 N 篇（0=全部）")
    ap.add_argument("--lang-min", type=float, default=0.65)
    ap.add_argument("--batch", type=int, default=64, help="打分时每个推理批次的篇数")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2), help="Spark 本地并行度，也是语言识别的分区数")
    ap.add_argument("--score-partitions", type=int, default=1, help="打分阶段的分区数；用 GPU 时保持 1")
    ap.add_argument("--device", default="mps", choices=["mps", "cpu"])
    ap.add_argument("--fp16", action="store_true")
    ap.add_argument("--arrow-batch", type=int, default=2000, help="每个 Arrow 批次的行数，也就是 mapInPandas 每次拿到的行数")
    ap.add_argument("--to-iceberg", action="store_true")
    args = ap.parse_args()

    import p_env as E

    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)  # 让 Spark 的 Python 工作进程也用当前虚拟环境，否则可能找不到 torch、fasttext
    os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")  # macOS 上 Spark 用 fork 启动工作进程，不设这个可能在加载 torch 时崩溃
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")  # 分词器在 fork 出来的进程里自带多线程会刷警告，这里关掉

    lid_path = os.path.join(E.OUT, "lid.176.bin")
    if not os.path.isfile(lid_path):
        print("下载 fastText 语言识别模型 …")
        urllib.request.urlretrieve(LID_URL, lid_path)

    from pyspark.sql import SparkSession, functions as F
    from pyspark.sql.types import DoubleType, StringType, StructField, StructType

    spark = (SparkSession.builder.master(f"local[{args.workers}]").appName("p4_score_spark")  # local[N]：本机 N 个并行任务
             .config("spark.driver.memory", "8g")  # 本地模式下 driver 和 executor 是同一个 JVM，内存都从这里分配
             .config("spark.sql.execution.arrow.maxRecordsPerBatch", args.arrow_batch)  # 控制每次传给 Python 的行数
             .config("spark.python.worker.reuse", "true")  # 复用 Python 工作进程，避免每个任务都重新启动
             .config("spark.sql.shuffle.partitions", args.workers)
             .getOrCreate())
    spark.sparkContext.setLogLevel("WARN")  # 只显示警告和错误，日志不刷屏

    src = sorted(glob.glob(os.path.join(E.STEP["03_dedup"], "docs-*.parquet")))
    if not src:
        raise SystemExit("03_dedup 里没有数据，先运行第 3 步")
    df = spark.read.parquet(*src).filter(F.col("kept"))  # *src 把文件列表展开成多个参数；只处理去重后保留的文档
    if args.limit:
        df = df.orderBy("doc_id").limit(args.limit)  # 排序后取前 N 篇，保证每次取到同一批
    df = df.drop("kept")  # kept 在本步会重新计算，先去掉旧的

    t0 = time.time()  # ① 语言识别
    lang_schema = StructType(df.schema.fields + [StructField("lang", StringType()), StructField("lang_score", DoubleType())])  # mapInPandas 必须提前声明输出结构：原有列 + 两个新列
    df_l = df.repartition(args.workers).mapInPandas(make_lang_fn(lid_path), schema=lang_schema).cache()  # repartition 切成 workers 份并行；cache 把结果留在内存，下一阶段不用重算
    n = df_l.count()  # Spark 是惰性执行的，count 这个"动作"才会真正触发计算
    print(f"① 语言识别：{n} 篇 · {args.workers} 个分区 · {time.time() - t0:.1f}s")
    df_l.groupBy("lang").count().orderBy(F.desc("count")).show(5)

    t1 = time.time()  # ② 质量打分
    score_schema = StructType(df_l.schema.fields + [StructField("edu_score", DoubleType())])
    df_s = df_l.coalesce(args.score_partitions).mapInPandas(make_score_fn(args.device, args.batch, args.fp16), schema=score_schema)  # coalesce 合并分区但不做 shuffle，比 repartition 便宜
    tmp = os.path.join(E.STEP["04_scored"], "_spark_out")
    shutil.rmtree(tmp, ignore_errors=True)  # 删掉上次的临时输出
    df_s.write.mode("overwrite").parquet(tmp)  # 写文件是"动作"，这一步才真正执行打分
    print(f"② 质量打分：{args.score_partitions} 个分区 · {args.device}{' · fp16' if args.fp16 else ''} · {time.time() - t1:.0f}s")
    spark.stop()

    import pandas as pd  # ③ 转回和其它步骤一致的分片格式，后处理与 p4_score.py 完全相同

    out = pd.read_parquet(tmp).sort_values("doc_id").reset_index(drop=True)  # 读整个目录下的 part 文件；按 doc_id 排序让结果顺序固定
    out["edu_int"] = out.edu_score.round().clip(0, 5).astype(int)
    out["kept"] = (out.lang == "en") & (out.lang_score >= args.lang_min)
    print("教育价值分档（整数）：", out[out.kept].edu_int.value_counts().sort_index().to_dict())
    print(f"英文且置信度≥{args.lang_min}：{int(out.kept.sum())}/{len(out)}；其中 edu≥3：{int((out.kept & (out.edu_int >= 3)).sum())}")
    E.write_docs(out, "04_scored")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"总耗时 {time.time() - t0:.0f}s")
    if args.to_iceberg:
        E.stats_to_iceberg(out, "pretrain.docs_scored")


if __name__ == "__main__":  # Spark 工作进程会反序列化本文件里的函数；加这层保护，避免它们重复执行 main
    main()
