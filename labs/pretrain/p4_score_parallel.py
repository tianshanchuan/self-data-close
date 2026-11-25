"""第 4 步（并行版）：和 p4_score.py 做同样的事、输出完全相同的列，只是更快、能断点续跑。

p4 的两部分瓶颈不一样，所以用了不同的并行方式：
  ① 语言识别（fastText）：纯 CPU 计算 → 多进程 Pool，每个进程各加载一份模型，分块并行识别
  ② 质量打分（Transformer）：GPU（MPS）计算 → 多开进程反而会抢同一块 GPU，所以不用多进程，而是：
     - 生产者线程负责分词（CPU），主线程负责 GPU 推理，两者同时进行（分词不再让 GPU 干等）
     - 按文本长度排序后再分批：同一批长度接近，padding 少，GPU 少做无用功（通常是最大的提速来源）
     - 可选半精度 --fp16：MPS 上更快、更省显存，分数和单精度有极小差异
  ③ 断点续跑：每打完 --chunk 篇就把分数存盘，中途中断后重新运行会跳过已完成的部分

运行：python labs/pretrain/p4_score_parallel.py --limit 20000 --workers 6
      python labs/pretrain/p4_score_parallel.py --workers 6 --fp16 --to-iceberg
      python labs/pretrain/p4_score_parallel.py --fresh                       （清掉断点，从头打分）
"""
import argparse
import glob
import os
import queue  # 线程安全的队列：生产者线程放、主线程取
import threading
import time
import urllib.request
import multiprocessing as mp  # 多进程：把任务分给多个子进程并行执行
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 让子进程也能 import 同目录的 p_env、p4_workers
import p4_workers as W  # 多进程工作函数放在独立模块里，子进程才能导入（见该文件说明）
import p_env as E

LID_URL = "https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin"
CLF = "HuggingFaceFW/fineweb-edu-classifier"
def detect_lang(texts, path, workers, chunk=2000):
    """多进程语言识别：texts 切成若干块，交给进程池并行处理，结果按原顺序拼回。"""
    blocks = [texts[i:i + chunk] for i in range(0, len(texts), chunk)]  # 每块 2000 篇
    langs, scores = [], []
    if workers <= 1:  # 单进程模式：不起子进程，排查问题时用
        W.lid_init(path)
        res = map(W.lid_chunk, blocks)
        pool = None
    else:
        ctx = mp.get_context("spawn")  # 显式用 spawn：macOS 默认方式，和 torch 一起用最稳妥（fork 可能死锁）
        pool = ctx.Pool(processes=workers, initializer=W.lid_init, initargs=(path,))  # 每个子进程启动时加载一次模型
        res = pool.imap(W.lid_chunk, blocks)  # imap 按提交顺序返回结果，所以拼接后顺序和输入一致
    print(f"  语言识别：{len(blocks)} 块 · {workers} 个进程（子进程启动、加载模型需要几秒）", flush=True)  # flush=True：立刻输出，不等缓冲区满
    try:
        for n, (l, s) in enumerate(res, 1):  # enumerate(..., 1) 序号从 1 开始
            langs += l
            scores += s
            print(f"  语言识别 {min(n * chunk, len(texts))}/{len(texts)}", flush=True)  # 每块一行；不用 \r 原地刷新，Jupyter 和重定向到文件时都能看到
    finally:  # 无论成功还是出错都关闭进程池，避免残留子进程
        if pool is not None:
            pool.close()
            pool.join()
    return langs, scores


def producer(tok, texts, order, batch, q, err):
    """生产者线程：按排好的顺序分词，把 (这批的原始行号, 分词结果) 放进队列。"""
    try:
        for i in range(0, len(order), batch):
            idx = order[i:i + batch]  # 这一批在原表里的行号
            enc = tok([texts[j] for j in idx], truncation=True, max_length=512, padding=True, return_tensors="pt")  # 同批长度相近，padding 很少
            q.put((idx, enc))  # 队列满了会阻塞等待，自然限制了内存占用
    except Exception as e:  # noqa: BLE001 —— 线程里的异常不会自动传给主线程，先存起来
        err.append(e)
    finally:  # finally：无论成功还是出错都会执行
        q.put(None)  # 放一个 None 作为"结束"信号


def score_edu(texts, dev, batch, fp16, part_dir, chunk):
    """GPU 打分：分词和推理流水线并行，按长度分桶，按 chunk 存盘支持断点续跑。"""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(CLF)  # fast 分词器底层是 Rust，分词时会释放 GIL，所以放在线程里能和主线程真正并行
    model = AutoModelForSequenceClassification.from_pretrained(CLF).to(dev).eval()
    if fp16:
        model = model.half()  # 权重转成半精度
    out = np.full(len(texts), np.nan, dtype=np.float32)  # 先全部填 NaN，打完分的位置再写入；NaN 表示"还没算"
    t0, done = time.time(), 0
    for c0 in range(0, len(texts), chunk):  # 外层按 chunk 分段：每段独立完成、独立存盘
        part = os.path.join(part_dir, f"score-{c0 // chunk:04d}.npy")
        if os.path.isfile(part):  # 断点续跑：这一段以前算过就直接读结果
            out[c0:c0 + chunk] = np.load(part)
            continue
        seg = list(range(c0, min(c0 + chunk, len(texts))))  # 这一段的行号
        order = sorted(seg, key=lambda j: len(texts[j]))  # 按字符长度从短到长排序，字符数和 token 数大致成正比
        q, err = queue.Queue(maxsize=8), []  # 最多缓存 8 批分词结果
        nb = 0  # 本段已推理的批数
        th = threading.Thread(target=producer, args=(tok, texts, order, batch, q, err), daemon=True)  # daemon=True：主程序退出时线程跟着结束
        th.start()
        print(f"  打分：第 {c0 // chunk + 1} 段（{len(seg)} 篇）开始", flush=True)
        with torch.no_grad():  # 推理不算梯度
            while (item := q.get()) is not None:  # := 海象运算符：取出一项并同时判断；取到 None 说明分词结束
                idx, enc = item
                enc = {k: v.to(dev) for k, v in enc.items()}  # 把 input_ids、attention_mask 搬到 GPU
                logits = model(**enc).logits.squeeze(-1).float().cpu().numpy()  # .float() 把半精度结果转回单精度再存
                out[idx] = logits  # numpy 花式索引：按行号列表一次写回原位置，排序带来的乱序在这里还原
                done += len(idx)
                nb += 1
                if nb == 1 or nb % 10 == 0:  # 第 1 批和之后每 10 批打印一次，确认没有卡住
                    print(f"    批 {nb} · 本段已完成 {min(nb * batch, len(seg))}/{len(seg)} · 当前批 token 长度 {enc['input_ids'].shape[1]} · {done / max(1e-6, time.time() - t0):.1f} 篇/秒 · q={q.qsize()}", flush=True)  # shape[1] 是本批补齐后的长度；q 是排队等推理的批数，长期为 0 说明分词跟不上
        th.join()  # 等生产者线程彻底结束
        if err:
            raise err[0]  # 把线程里的异常在主线程重新抛出
        np.save(part, out[c0:c0 + chunk])  # 这一段算完立刻存盘
        rate = done / max(1e-6, time.time() - t0)
        print(f"  打分 {min(c0 + chunk, len(texts))}/{len(texts)} · {rate:.0f} 篇/秒（本次运行）", flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只给前 N 篇打分（0=全部）")
    ap.add_argument("--lang-min", type=float, default=0.65)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2), help="语言识别的进程数，默认 CPU 核数 −2")  # 留两个核给系统和主进程
    ap.add_argument("--chunk", type=int, default=5000, help="每打完多少篇存一次断点")
    ap.add_argument("--fp16", action="store_true", help="半精度推理：更快，分数有极小差异")
    ap.add_argument("--fresh", action="store_true", help="删除旧断点，从头打分")
    ap.add_argument("--to-iceberg", action="store_true")
    args = ap.parse_args()

    import torch

    print(f"读取第 3 步结果 …", flush=True)
    df = E.read_docs("03_dedup")
    df = df[df.kept].reset_index(drop=True)
    if args.limit:
        df = df.iloc[: args.limit].reset_index(drop=True)
    part_dir = os.path.join(E.STEP["04_scored"], f"parts_n{len(df)}{'_fp16' if args.fp16 else ''}")  # 断点目录名带上篇数和精度，换参数不会误用旧断点
    if args.fresh:
        for f in glob.glob(os.path.join(part_dir, "*.npy")):
            os.remove(f)
    os.makedirs(part_dir, exist_ok=True)

    lid_path = os.path.join(E.OUT, "lid.176.bin")
    if not os.path.isfile(lid_path):
        print("下载 fastText 语言识别模型 …")
        urllib.request.urlretrieve(LID_URL, lid_path)
    t = time.time()
    lang_in = [s.replace("\n", " ")[:2000] for s in df.text]  # fastText 要求单行输入；只送前 2000 字符，也减少传给子进程的数据量
    df["lang"], df["lang_score"] = detect_lang(lang_in, lid_path, args.workers)  # 两个返回值分别赋给两列
    print(f"① 语言识别：{len(df)} 篇 · {args.workers} 个进程 · {time.time() - t:.1f}s · 分布 {df.lang.value_counts().head(5).to_dict()}")

    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    print(f"加载质量分类器（首次运行需下载约 400MB）…", flush=True)
    t = time.time()
    df["edu_score"] = score_edu(list(df.text), dev, args.batch, args.fp16, part_dir, args.chunk).round(3)
    print(f"② 质量打分：{dev}{' · fp16' if args.fp16 else ''} · {time.time() - t:.0f}s")

    df["edu_int"] = df.edu_score.round().clip(0, 5).astype(int)  # 和 p4_score.py 完全相同的后处理，第 5 步无需改动
    df["kept"] = (df.lang == "en") & (df.lang_score >= args.lang_min)
    print("教育价值分档（整数）：", df[df.kept].edu_int.value_counts().sort_index().to_dict())
    print(f"英文且置信度≥{args.lang_min}：{int(df.kept.sum())}/{len(df)}；其中 edu≥3：{int((df.kept & (df.edu_int >= 3)).sum())}")
    E.write_docs(df, "04_scored")
    if args.to_iceberg:
        E.stats_to_iceberg(df, "pretrain.docs_scored")


if __name__ == "__main__":  # 必须有：spawn 方式下子进程会重新导入本文件，没有这层保护会重复执行 main
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")  # 关掉分词器自带的多线程，避免和多进程冲突
    mp.freeze_support()  # 打包或特殊环境下多进程的兼容写法，普通运行时不起作用
    main()
