#!/usr/bin/env python3
"""n4 过滤与诊断：规则判断 keep，并给出诊断列。CPT 语料不按质量分截断，这里只标记，不做阈值之外的删减。

用法：python n4_filter.py --chapters 03_dedup/chapters.parquet [--min-cjk 0.6 --min-chars 300]
keep = dup_flag 为 none 且 cjk_ratio >= min-cjk 且 n_chars >= min-chars 且 repl_char_ratio <= 0.01。
drop_reason：dup_flag（重复章节）、low_cjk、too_short、garbled、none。
"""
import argparse
import json
import os
import time

import pandas as pd

import n_env as E

CJK_RE = r"[\u4e00-\u9fff]"


def features(text):
    import re
    non_space = re.sub(r"\s", "", text)
    n = max(1, len(non_space))
    cjk = len(re.findall(CJK_RE, text))
    repl = text.count("\ufffd")
    lines = [ln for ln in text.split("\n") if ln.strip()]
    rep = 1 - len(set(lines)) / len(lines) if lines else 0.0
    return cjk / n, repl / n, rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("chapters")  # 改为位置参数：卡片侧把上游版本解析结果作为第一个命令行参数传入（IN_CHAPTERS）
    ap.add_argument("--min-cjk", type=float, default=0.6)
    ap.add_argument("--min-chars", type=int, default=300)
    ap.add_argument("--strict-lineage", action="store_true", help="要求 n3 summary 与输入产物指纹一致")
    ap.add_argument("--out", default=E.STEP["04_filtered"])
    a = ap.parse_args()
    started = time.time()
    E.require_file(a.chapters, "去重章节输入 ")
    E.verify_upstream_summary(a.chapters, "n3_dedup", a.strict_lineage)
    os.makedirs(a.out, exist_ok=True)
    print("n4 参数：" + json.dumps(vars(a), ensure_ascii=False))
    df = pd.read_parquet(a.chapters)
    E.require_columns(df, ["book_id", "chapter_idx", "text", "n_chars", "role", "dup_flag", "dup_of"],
                      "n3 chapters.parquet ")
    if df.text.isna().any() or not df.text.map(lambda x: isinstance(x, str)).all():
        raise E.Exit2("n3 chapters.parquet 的 text 含空值或非字符串")
    actual_n_chars = df.text.map(len)
    if not (df.n_chars.astype(int).to_numpy() == actual_n_chars.to_numpy()).all():
        raise E.Exit2("n3 chapters.parquet 的 n_chars 与 text 实际长度不一致")
    feats = [features(t) for t in df.text]
    df["cjk_ratio"] = [f[0] for f in feats]
    df["repl_char_ratio"] = [f[1] for f in feats]
    df["rep_ratio"] = [f[2] for f in feats]
    reasons = []
    for _, r in df.iterrows():
        if r.dup_flag != "none":
            reasons.append(r.dup_flag)
        elif r.repl_char_ratio > 0.01:
            reasons.append("garbled")
        elif r.cjk_ratio < a.min_cjk:
            reasons.append("low_cjk")
        elif r.n_chars < a.min_chars:
            reasons.append("too_short")
        else:
            reasons.append("none")
    df["drop_reason"] = reasons
    df["keep"] = df.drop_reason == "none"
    # 列顺序按规格页：cjk_ratio, repl_char_ratio, rep_ratio, keep, drop_reason
    head = [c for c in df.columns if c not in ("cjk_ratio", "repl_char_ratio", "rep_ratio", "keep", "drop_reason")]
    df = df[head + ["cjk_ratio", "repl_char_ratio", "rep_ratio", "keep", "drop_reason"]]
    df.to_parquet(os.path.join(a.out, "chapters.parquet"), index=False)
    by_reason = df.drop_reason.value_counts().to_dict()
    report = {
        "input": {"path": a.chapters, "sha256": E.sha256_file(a.chapters)},
        "thresholds": {"min_cjk": a.min_cjk, "min_chars": a.min_chars, "max_repl_ratio": 0.01},
        "chapters": len(df), "kept": int(df.keep.sum()), "by_reason": by_reason,
    }
    report_path = os.path.join(a.out, "report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    E.write_summary(a.out, "n4_filter", True, started, vars(a),
                    [{"path": a.chapters, "sha256": E.sha256_file(a.chapters)}],
                    [{"path": os.path.join(a.out, "chapters.parquet"), "sha256": E.sha256_file(os.path.join(a.out, "chapters.parquet"))},
                     {"path": report_path, "sha256": E.sha256_file(report_path)}],
                    {"chapters": len(df), "kept": int(df.keep.sum()), "by_reason": by_reason}, [])
    rng = E.rng_for(4)
    drop = df[df.drop_reason != "none"]
    samples = [f"{r.book_id}#{r.chapter_idx} {r.drop_reason}（cjk {r.cjk_ratio:.2f}，{r.n_chars} 字）"
               for _, r in (drop.sample(min(5, len(drop)), random_state=rng.randint(0, 10**6)).iterrows() if len(drop) else [])]
    q = {p: round(float(df.cjk_ratio.quantile(p)), 3) for p in (0.05, 0.5, 0.95)}
    kept = int(df.keep.sum())
    gone = int((~df.keep).sum())
    E.write_review(a.out, "n4 规则过滤与诊断打分", {
        "章数": len(df), "保留": kept, "丢弃": gone,
        "按原因": by_reason, "阈值": f"min_cjk={a.min_cjk} min_chars={a.min_chars} repl<=0.01",
        "cjk_ratio 分位": q,
        "质量分用途": "只做诊断，不截断 CPT 语料",
    }, samples=samples, warnings=[],
        extra_md=E.card_md(
            "上一张只回答「重复不重复」，不回答「这段文字能不能用来训练」。空壳章、乱码章、超短章如果混进 CPT，"
            "模型会学到「这一章本来就是空的」，而且 token 预算会被这些章撑大——按章数算够了，按有效字数算根本不够。",
            "四条硬规则按顺序判，命中即停：替换字符比例超过 1% 判 garbled；汉字占比低于 min_cjk 判 low_cjk；"
            "字数低于 min_chars 判 too_short；去重标记不是 none 的判 chapter_dup 或 leak_to_holdout。"
            "同时把 cjk_ratio、rep_ratio 的分位数算出来做诊断，但质量分不参与截断。",
            "给出「可进训练的章」的唯一名单（keep=True），并让每一条丢弃都带一个可复核的原因；"
            "下游 n6 只读 keep=True 的章，不再自己判断。",
            [("可进训练的章", f"{len(df)} 章全在池子里，没有任何判定", f"keep=True 共 {kept} 章（{kept / max(1, len(df)):.1%}）"),
             ("被剔除的章", "无判定", f"{gone} 章（" + "、".join(f"{k} {v}" for k, v in sorted(by_reason.items(), key=lambda x: -x[1]) if k != "none") + "）"),
             ("汉字占比", "未统计", f"p05 {q[0.05]} · p50 {q[0.5]} · p95 {q[0.95]}"),
             ("丢弃原因", "无", "每章写 drop_reason，可逐条复核"),
             ("质量分", "—", "只做诊断，不参与截断")],
            "注意丢弃原因的分布：如果 chapter_dup 占绝大多数、而 too_short 只有个位数，说明空壳章在去重那一步就被标记了，"
            "真正因为「太短」被拦下的很少——这时候要回头看 01 的切章，而不是调 min_chars。"))
    print("n4 完成：保留", int(df.keep.sum()), "章；原因", by_reason)


if __name__ == "__main__":
    main()
