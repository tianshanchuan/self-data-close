#!/usr/bin/env python3
"""replay 语料准备：中文通用语料按「维基打底 + SkyPile 可选掺入」构建 replay.txt。

为什么不让模型自己编：replay 的唯一作用是把基座「原本就会的通用中文」在 CPT 里复习一遍，
语料必须代表人类写的通用中文这个目标分布。用 LLM 生成等于拿模型自己的输出再训一遍自己，
分布会收窄、风格会自我强化，防遗忘的效果反而更差，还可能把幻觉写进权重。

配比：--skypile-ratio 是 SkyPile 占最终语料的**字数比例**，默认 0.15（10%~20% 区间）。
不传 --skypile-file 时 skypile_ratio 自动按 0 处理，退化成纯维基打底。

规模：A 组 train 实测约 2427 个 4096-token 窗口，按 8:2 需要约 607 个 replay 窗口
≈ 248 万 token ≈ 337 万字（1.3593 字/token）。默认给 380 万字：网页文本实测 1.41 字/token，
按 350 万估会差 3~4% 的窗口，n6 就会循环复用。给 --chapters + --manifest 时会实际算一遍
并报告「够不够不循环」；换书或换过滤参数后这个数会变，别把它当常数。

用法：
  python n_replay.py --wiki-file replay_raw/wiki.json \
      [--skypile-file replay_raw/skypile.parquet --skypile-ratio 0.15] \
      [--skypile-auto] \
      --target-chars 3800000 [--publish-to ../../data/projects/<id>/inputs/novel/replay.txt] \
      --out 00_replay

--skypile-auto 不是「让模型生成语料」，而是流式抓取公开数据集 SkyPile 的前 1500 行
（单个分片 1.3GB，只读开头几 MB），缓存到 wiki 同目录，下次直接复用。
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import time

import n_env as E

TEXT_KEYS = ("completion", "text", "content", "article", "body")
NOVEL_PER_GROUP = 8      # 与 n6 的 8:2 配比保持一致
REPLAY_PER_GROUP = 2
# SkyPile 单个分片约 1.3GB，整份 441 个分片约 590GB；只需要几十万字，所以流式读前 N 行就停。
# 走 hf-mirror（国内直连 huggingface.co 常超时），jsonl 每行一个 {"text": ...} 文档。
SKYPILE_URL = ("https://hf-mirror.com/datasets/Skywork/SkyPile-150B/resolve/main/"
               "data/2020-40_zh_head_0000.jsonl")
SKYPILE_AUTO_LINES = 1500
WS = re.compile(r"[ \t\u3000]+")
SKIP_PREFIX = ("参考", "参见", "外部链接", "注释", "参考文献", "分类", "目录")


def load_rows(path):
    """支持三种落盘形态：json 数组 / jsonl / parquet。"""
    if path.endswith(".parquet"):
        import pandas as pd
        return pd.read_parquet(path).to_dict("records")
    if path.endswith(".jsonl"):
        return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    return data


def pick_text(row):
    for k in TEXT_KEYS:
        v = row.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def clean(text):
    """压平空白、丢掉目录/参考文献这类结构性残渣，段内不留换行。"""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = WS.sub(" ", t)
    paras = []
    for p in t.split("\n"):
        p = p.strip()
        if len(p) < 40:                      # 标题、空行、脚注碎片
            continue
        if p.startswith(SKIP_PREFIX):
            continue
        paras.append(p)
    t = re.sub(r"\s+", "", "".join(paras))
    return t.strip()


def harvest(path, want_chars, seen, stats, min_chars, max_chars, rng, rows=None):
    """从一份语料里取到 want_chars 字，返回 (段落列表, 字数)。

    rows 可传入已加载的行列表，用于「维基补足 SkyPile 缺口」时避免重复读 500MB dump。
    seen 是全局去重集合，两次调用不会取到同一段。
    """
    if rows is None:
        rows = load_rows(path)
    if not isinstance(rows, list):
        raise E.Exit2(f"{path} 解析后不是行列表")
    rng.shuffle(rows)
    kept, total = [], 0
    for row in rows:
        t = clean(pick_text(row))
        if not t:
            stats["empty"] += 1
            continue
        if len(t) < min_chars:
            stats["short"] += 1
            continue
        if len(t) > max_chars:
            cut = t[:max_chars]
            t = cut[:cut.rfind("。") + 1] if "。" in cut else cut
            stats["trimmed"] += 1
        h = hashlib.sha256(t.encode("utf-8")).hexdigest()
        if h in seen:
            stats["dup"] += 1
            continue
        seen.add(h)
        kept.append(t)
        total += len(t)
        if total >= want_chars:
            break
    return kept, total


def fetch_skypile(url, dest, lines=SKYPILE_AUTO_LINES, max_bytes=12_000_000):
    """流式读 SkyPile 分片的前 lines 行，边读边停，不落整块 1.3GB。

    这不是「生成」语料，只是把公开数据集的一小段抓下来；replay 必须是人类写的文本，
    模型自己生成再喂回去就是自我蒸馏。
    """
    import urllib.request
    tmp = dest + ".part"
    got, downloaded, buf = 0, 0, b""
    with urllib.request.urlopen(url, timeout=180) as resp, open(tmp, "w", encoding="utf-8") as f:
        while got < lines and downloaded < max_bytes:
            chunk = resp.read(1 << 20)          # 1MB 一块，避免单次 read 等太久
            if not chunk:
                break
            downloaded += len(chunk)
            buf += chunk
            parts = buf.split(b"\n")
            buf = parts.pop()                   # 最后一段可能不完整，留到下一轮
            for raw in parts:
                s = raw.decode("utf-8", "ignore").strip()
                if not s:
                    continue
                f.write(s + "\n")
                got += 1
                if got >= lines:
                    break
    if got == 0:
        raise E.Exit2(f"SkyPile 抓取到 0 行：{url}")
    os.replace(tmp, dest)
    return got


def need_tokens(chapters, manifest, chars_per_token, ctx=4096):
    """按 A 组 train 章估 n6 需要的 replay token 数（8:2 不循环）。"""
    import pandas as pd
    df = pd.read_parquet(chapters)
    man = json.load(open(manifest, encoding="utf-8"))
    a_books = {b["book_id"] for b in man.get("books", []) if b.get("group") == "A"}
    train = {(c["book_id"], int(c["chapter_idx"])) for c in man.get("chapters", []) if c["role"] == "train"}
    sub = df[[(str(b), int(i)) in train for b, i in zip(df.book_id, df.chapter_idx)]]
    sub = sub[sub.book_id.isin(a_books)]
    if "dup_flag" in sub.columns:                 # 下游只取 dup_flag == none
        sub = sub[sub.dup_flag == "none"]
    chars = int(sub.n_chars.sum())
    novel_tokens = int(chars / chars_per_token)
    windows = novel_tokens // ctx
    return {"novel_chars": chars, "novel_tokens": novel_tokens, "novel_windows": windows,
            "need_replay_tokens": (windows // NOVEL_PER_GROUP) * REPLAY_PER_GROUP * ctx}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wiki-file", required=True, help="维基语料（json/jsonl/parquet），打底用")
    ap.add_argument("--skypile-file", default="", help="SkyPile 语料（parquet/jsonl），可选")
    ap.add_argument("--skypile-auto", action="store_true",
                    help="没给 SkyPile 文件时，流式抓取官方数据集前 1500 行并缓存到 wiki 同目录")
    ap.add_argument("--skypile-ratio", type=float, default=0.15, help="SkyPile 占最终语料的字数比例，0~0.5")
    ap.add_argument("--target-chars", type=int, default=3_800_000)
    ap.add_argument("--min-chars", type=int, default=200)
    ap.add_argument("--max-chars", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--chars-per-token", type=float, default=1.3593)
    ap.add_argument("--chapters", default="", help="可选：用于估算够不够 8:2 不循环；由 IN_CHAPTERS 注入")
    ap.add_argument("--manifest", default="", help="可选：配合 --chapters；由 IN_MANIFEST 注入")
    ap.add_argument("--publish-to", default="", help="可选：把成品复制到 inputs/novel/replay.txt")
    ap.add_argument("--out", default=E.STEP["00_replay"])
    a = ap.parse_args()

    started = time.time()
    if not a.wiki_file or not os.path.isfile(a.wiki_file):
        raise E.Exit2(
            f"维基语料不存在：{a.wiki_file or '（未填）'}\n"
            "先下载中文维基 dump 再跑这张卡：推荐 HuggingFace 的 0xDing/wikipedia-cn-20230720-filtered"
            "（单个 json，约 524MB，CC BY-SA 3.0），放到 inputs/novel/replay_raw/wiki.json。\n"
            "国内直连 huggingface.co 容易超时，把域名换成 hf-mirror.com 即可；"
            "下载完先确认文件不是限流返回的几百字节错误页。\n"
            "SkyPile（Skywork/SkyPile-150B）是可选的，留空就是纯维基打底。"
        )
    if a.skypile_file:
        E.require_file(a.skypile_file, "SkyPile 语料 ")
    warnings = []
    skypile_auto_used = False
    if a.skypile_auto:
        # 显式给了非空文件就以它为准；没给、路径不存在、或是 0 字节空文件时才自动抓。
        blank = (not a.skypile_file) or (not os.path.isfile(a.skypile_file)) \
            or os.path.getsize(a.skypile_file) == 0
        if blank:
            dest = os.path.join(os.path.dirname(os.path.abspath(a.wiki_file)), "skypile_sample.jsonl")
            if not (os.path.isfile(dest) and os.path.getsize(dest) > 0):
                print(f"SkyPile 自动抓取：前 {SKYPILE_AUTO_LINES} 行 → {dest}")
                try:
                    n = fetch_skypile(SKYPILE_URL, dest)
                    print(f"SkyPile 自动抓取完成：{n} 行 / {os.path.getsize(dest) / 1e6:.1f} MB")
                except Exception as e:      # 抓不到不该挡住产出，交给维基补足
                    warnings.append(f"SkyPile 自动抓取失败：{e}；本步按维基打底补足")
            if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                a.skypile_file = dest
                skypile_auto_used = True
    ratio = max(0.0, min(0.5, a.skypile_ratio)) if a.skypile_file else 0.0
    os.makedirs(a.out, exist_ok=True)
    print("replay 参数：" + json.dumps(vars(a), ensure_ascii=False))

    rng = random.Random(a.seed)
    seen = set()
    wiki_target = int(round(a.target_chars * (1 - ratio)))
    sky_target = a.target_chars - wiki_target

    # 维基是「打底」：先加载一次，SkyPile 不够时直接从同一批行里补足，不重复读 500MB dump。
    wiki_rows = load_rows(a.wiki_file)
    if not isinstance(wiki_rows, list):
        raise E.Exit2(f"维基语料 {a.wiki_file} 解析后不是行列表")
    wiki_stats = {"empty": 0, "short": 0, "trimmed": 0, "dup": 0}
    wiki, wiki_chars = harvest(a.wiki_file, wiki_target, seen, wiki_stats,
                               a.min_chars, a.max_chars, rng, rows=wiki_rows)

    sky, sky_chars = [], 0
    sky_stats = {"empty": 0, "short": 0, "trimmed": 0, "dup": 0}
    backfilled = 0
    if a.skypile_file:
        if os.path.getsize(a.skypile_file) == 0:
            warnings.append(f"SkyPile 文件是空的（0 字节）：{os.path.basename(a.skypile_file)}；"
                            "本步按维基打底补足目标字数，实际掺入比例为 0%")
        sky, sky_chars = harvest(a.skypile_file, sky_target, seen, sky_stats,
                                 a.min_chars, a.max_chars, rng)
        gap = sky_target - sky_chars
        if gap > 0:
            more, more_chars = harvest(a.wiki_file, gap, seen, wiki_stats,
                                       a.min_chars, a.max_chars, rng, rows=wiki_rows)
            wiki.extend(more)
            wiki_chars += more_chars
            backfilled = more_chars
            warnings.append(f"SkyPile 只取到 {sky_chars} 字（目标 {sky_target}），"
                            f"已从维基补足 {more_chars} 字；实际掺入比例低于请求的 {ratio:.0%}")

    lines = wiki + sky
    total = sum(len(t) for t in lines)
    if total < a.target_chars * 0.95:
        raise E.Exit2(f"合格语料只有 {total} 字，不足目标 {a.target_chars} 的 95%"
                      f"（维基 {wiki_chars} + SkyPile {sky_chars}）。"
                      f"语料太少会让 n6 反复循环 replay（replay_cycles 会很高）；"
                      f"换更完整的源或调小 --target-chars")
    rng.shuffle(lines)   # 必须打散：n6 取最后 5% 行做 val，按来源堆会让 val 只剩一种文体

    path = os.path.join(a.out, "replay.txt")
    with open(path, "w", encoding="utf-8") as f:
        for t in lines:
            f.write(t + "\n")

    est_tokens = int(total / a.chars_per_token)
    train_est_tokens = int(total * 0.95 / a.chars_per_token)   # n6 取最后 5% 行做 val_replay
    achieved_sky = round(sky_chars / max(1, total), 4)
    need = None
    if a.chapters and a.manifest:
        try:
            need = need_tokens(a.chapters, a.manifest, a.chars_per_token)
            # 只看训练段，并留 5% 余量：分词器在网页文本上的实际压缩率通常比 1.3593 更高，
            # 按总量估算会偏乐观（本项目实测 1.41 字/token，估出的窗口数比真实多约 4%）。
            if train_est_tokens < need["need_replay_tokens"] * 1.05:
                warnings.append(f"replay 训练段约 {train_est_tokens} token，低于 8:2 不循环所需 "
                                f"{need['need_replay_tokens']} token 的 105%；n6 会循环复用（replay_cycles>0）")
        except Exception as e:  # 估算失败不该挡住产出
            warnings.append(f"估算所需 replay token 失败：{e}")

    report = {
        "sources": {"wiki": a.wiki_file, "skypile": a.skypile_file or None,
                    "skypile_auto": skypile_auto_used},
        "target_chars": a.target_chars,
        "lines": len(lines), "chars": total, "est_tokens": est_tokens,
        "train_est_tokens": train_est_tokens,
        "chars_per_token": a.chars_per_token,
        "wiki_chars": wiki_chars, "skypile_chars": sky_chars,
        "wiki_backfilled_chars": backfilled,
        "requested_skypile_ratio": ratio, "achieved_skypile_ratio": achieved_sky,
        "seed": a.seed, "min_chars": a.min_chars, "max_chars": a.max_chars,
        "dropped": {"wiki": wiki_stats, "skypile": sky_stats},
        "need": need,
        "published_to": a.publish_to or None,
    }
    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    if a.publish_to:
        os.makedirs(os.path.dirname(os.path.abspath(a.publish_to)), exist_ok=True)
        shutil.copyfile(path, a.publish_to)
        print("已复制到 " + a.publish_to)

    E.write_summary(a.out, "n_replay", True, started, vars(a),
                    [{"path": a.wiki_file, "sha256": E.sha256_file(a.wiki_file)}]
                    + ([{"path": a.skypile_file, "sha256": E.sha256_file(a.skypile_file)}] if a.skypile_file else []),
                    [{"path": path, "sha256": E.sha256_file(path)}],
                    {"lines": len(lines), "chars": total, "est_tokens": est_tokens,
                     "achieved_skypile_ratio": achieved_sky}, warnings)

    E.write_review(a.out, "replay 语料准备", {
        "行数": len(lines), "字数": total, "估算 token": est_tokens,
        "维基字数": wiki_chars, "SkyPile 字数": sky_chars,
        "SkyPile 实际占比": f"{achieved_sky:.1%}（请求 {ratio:.0%}）",
        "目标字数": a.target_chars,
        "8:2 不循环所需 token": (need or {}).get("need_replay_tokens", "未估算（缺 --chapters）"),
    }, warnings=warnings, extra_md=review_md(a, report))
    print(f"replay 完成：{len(lines)} 行 / {total} 字 / 约 {est_tokens} token / SkyPile {achieved_sky:.1%}")


def review_md(a, report):
    need = report.get("need") or {}
    src = report.get("sources") or {}
    lines = [
        "## 这份语料怎么来的", "",
        "- 打底：中文维基（`--wiki-file`），本步只按长度与结构行再洗一遍，不做简繁转换；"
        "用繁体 dump 请先自己转成简体，否则和小说正文的简体分布不一致。",
        f"- 掺入：SkyPile（`--skypile-file`），按字数占比 `--skypile-ratio`；不传该参数就是纯维基。"
        "SkyPile 不够时由维基补足到目标字数，实际占比会低于请求值并告警——可选源不该把整张卡卡死。",
    ]
    if src.get("skypile_auto"):
        lines.append(f"- 自动抓取：本次由 `--skypile-auto` 从 SkyPile 官方分片流式读了前 {SKYPILE_AUTO_LINES} 行，"
                     f"缓存为 `{os.path.basename(src.get('skypile') or '')}`；下次运行直接复用，不重复下载。"
                     "这是抓公开数据，不是让模型生成——后者是自我蒸馏，防遗忘会更差。")
    lines += [
        "- 清洗：段内压平空白、丢掉 <40 字的碎片与「参考/参见/外部链接」类残渣、按 sha256 去重、超长按句号截断。",
        "- 打散：固定 seed 打乱行序——n6 取最后 5% 行做 `val_replay.bin`，按来源堆叠会让验证集只剩一种文体。",
        "", "## 为什么不让模型自己生成", "",
        "replay 的作用是把基座原本就会的通用中文复习一遍，语料必须代表人类写的通用中文。"
        "用 LLM 生成等于拿模型输出再训自己（自我蒸馏），分布收窄、风格自我强化，防遗忘效果反而更差。",
        "", "## 够不够用", "",
    ]
    if need:
        train_tok = report.get("train_est_tokens") or 0
        need_tok = need.get("need_replay_tokens") or 0
        lines += [
            f"- A 组 train 约 {need.get('novel_chars')} 字 / {need.get('novel_tokens')} token / "
            f"{need.get('novel_windows')} 个 4096 窗口。",
            f"- 按 8:2 需要 {need_tok} token 的 replay；扣掉最后 5% 验证行后，训练段约 {train_tok} token。",
        ]
        ok = train_tok >= need_tok * 1.05
        lines.append(f"- 结论：{'够，n6 不会循环复用' if ok else '偏紧，n6 很可能循环复用（replay_cycles>0）'}；"
                     f"判定留了 5% 余量，因为分词器在网页文本上的实际压缩率通常比 1.3593 字/token 更高。"
                     f"{'' if ok else '把 --target-chars 调到 400 万以上再重跑。'}")
    else:
        lines.append(f"- 未传 --chapters/--manifest，未估算；当前约 {report.get('est_tokens')} token。"
                     "按经验 380 万字 ≈ 280 万 token 大致够 A 组按 8:2 不循环（实测 1.41 字/token），"
                     "真实需求要传 --chapters/--manifest 才能算准。")
    return lines


if __name__ == "__main__":
    main()
