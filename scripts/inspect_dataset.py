#!/usr/bin/env python3
"""校验数据集卡片：比对 DATASET_CARD.md 记录与 Parquet 实际行数，不一致即失败。

兼容两种卡片格式：
  - train：102 行，test：25 行        （单行合并）
  - - train：102 行 / - test：25 行   （每键一行）
缺卡片、缺行数、数字不一致都判失败（退出码 1），而不是静默通过。
"""
import argparse
import os
import re
import sys


def read_card(path):
    """返回 {train: int|None, test: int|None}；解析不出数字记 None。"""
    out = {"train": None, "test": None}
    if not os.path.isfile(path):
        return out
    text = open(path, encoding="utf-8").read()
    # 形如「train：102 行」「test：25 行」，允许行内/跨行
    for key in ("train", "test"):
        m = re.search(rf"{key}\s*[：:]\s*(\d+)\s*行", text)
        if m:
            out[key] = int(m.group(1))
    return out


def count_rows(path):
    import pyarrow.parquet as pq

    if not os.path.isfile(path):
        return None
    return pq.ParquetFile(path).metadata.num_rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    args = ap.parse_args()

    card_path = os.path.join(args.dir, "DATASET_CARD.md")
    card = read_card(card_path)
    train = count_rows(os.path.join(args.dir, "train.parquet"))
    test = count_rows(os.path.join(args.dir, "test.parquet"))

    print(f"数据集目录：{args.dir}")
    print(f"  卡片 train：{card['train']} 行；卡片 test：{card['test']} 行")
    print(f"  train.parquet：{train} 行")
    print(f"  test.parquet ：{test} 行")

    ok = True
    if not os.path.isfile(card_path):
        print(f"✗ 缺少数据集卡片：{card_path}")
        ok = False
    if train is None or test is None:
        print("✗ 缺少 parquet 文件，无法校验")
        ok = False
    if card["train"] is None or card["test"] is None:
        print("✗ 卡片里没有解析出 train/test 行数（格式不符）")
        ok = False
    if ok and card["train"] != train:
        print(f"✗ 不一致：卡片 train 为 {card['train']} 行，实际 {train} 行")
        ok = False
    if ok and card["test"] != test:
        print(f"✗ 不一致：卡片 test 为 {card['test']} 行，实际 {test} 行")
        ok = False

    if ok:
        print(f"✓ 一致性通过：卡片与 Parquet 行数一致（合计 {train + test} 行）")
        sys.exit(0)
    sys.exit(1)


if __name__ == "__main__":
    main()
