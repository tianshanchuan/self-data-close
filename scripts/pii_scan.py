#!/usr/bin/env python3
"""PII 扫描与脱敏：Presidio 识别邮箱/电话/信用卡/SSN 等，输出脱敏文本与命中报告。"""
import argparse
import json
import os
import time
from _common import write_json_atomic, write_jsonl_atomic, write_text_atomic  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="jsonl（每行含 text 字段）")
    ap.add_argument("--out", required=True, help="脱敏后的 jsonl")
    ap.add_argument("--report", required=True)
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()

    from presidio_analyzer import AnalyzerEngine
    from presidio_anonymizer import AnonymizerEngine

    need_input(args.input, "公开网页语料入库（data.fineweb）")
    rows = [json.loads(l) for l in open(args.input, encoding="utf-8") if l.strip()][: args.limit]
    t0 = time.time()
    analyzer = AnalyzerEngine()
    anonymizer = AnonymizerEngine()
    entities = ["EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD", "US_SSN", "IBAN_CODE", "IP_ADDRESS"]
    counts = {}
    redacted = 0
    out_rows = []
    samples = []
    for row in rows:
        text = row.get("text", "")
        if not text:
            continue
        results = analyzer.analyze(text=text, entities=entities, language="en")
        if results:
            redacted += 1
            anon = anonymizer.anonymize(text=text, analyzer_results=results)
            new_text = anon.text
            for r in results:
                counts[r.entity_type] = counts.get(r.entity_type, 0) + 1
            if len(samples) < 5:
                span = text[results[0].start:results[0].end]
                masked = (span[0] + "*" * max(0, len(span) - 2) + span[-1]) if len(span) > 2 else "*" * len(span)
                samples.append({"entity": results[0].entity_type, "span_len": len(span), "masked": masked[:40]})
        else:
            new_text = text
        out_rows.append({**row, "text": new_text, "pii_redacted": bool(results)})

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_jsonl_atomic(args.out, out_rows)
    report = {
        "task": "PII 扫描与脱敏（Presidio）",
        "docs": len(out_rows),
        "docs_with_pii": redacted,
        "pii_rate": round(redacted / max(1, len(out_rows)), 4),
        "entity_counts": counts,
        "samples": samples,
        "elapsedMs": int((time.time() - t0) * 1000),
    }
    write_json_atomic(args.report, report)
    print(f"扫描 {len(out_rows)} 条，命中 PII {redacted} 条（{report['pii_rate']:.1%}）")
    for k, v in counts.items():
        print(f"  {k}: {v}")
    for s in samples:
        print(f"  例：{s['entity']} → {s['before']}…")
    print(f"脱敏后写入 {args.out}；报告 {args.report}（{report['elapsedMs']}ms）")


if __name__ == "__main__":
    main()
