"""n_replay：维基打底 + SkyPile 可选。

重点锁两件事：
1. SkyPile 是可选源，它不够（甚至是 0 字节空文件）时由维基补足目标字数，不能把整张卡卡死；
2. 补足之后仍要如实报告「实际掺入比例低于请求值」，并给出告警。
"""
import json
import os

from conftest import run

PARA = ("中国的省级行政区划包括省、自治区、直辖市和特别行政区，各级地方政府在中央统一领导下行使职权。"
        "地理上中国地势西高东低，呈三级阶梯分布，青藏高原平均海拔四千米以上，被称为世界屋脊。")


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def wiki_rows(n=120, chars=300):
    out = []
    for i in range(n):
        t = f"第{i}条。" + PARA
        while len(t) < chars:
            t += PARA
        out.append({"text": t[:chars]})
    return out


def test_pure_wiki_reaches_target(tmp_path):
    """不传 SkyPile 就是纯维基，ratio 自动按 0 处理。"""
    wiki = tmp_path / "wiki.json"
    wiki.write_text(json.dumps(wiki_rows(), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out"
    p = run(["n_replay.py", "--wiki-file", str(wiki), "--target-chars", "10000",
             "--out", str(out)],
            env={"NOVEL_OUT": str(tmp_path), "NOVEL_TOKENIZER": "char"})
    rep = json.load(open(out / "report.json", encoding="utf-8"))
    assert rep["chars"] >= 9500
    assert rep["skypile_chars"] == 0
    assert rep["requested_skypile_ratio"] == 0.0
    assert rep["achieved_skypile_ratio"] == 0.0
    assert json.load(open(out / "summary.json", encoding="utf-8"))["warnings"] == []
    assert "replay 完成" in p.stdout


def test_empty_skypile_backfills_from_wiki(tmp_path):
    """0 字节的 SkyPile 文件：按维基补足，成功产出 + 两条告警。"""
    wiki = tmp_path / "wiki.json"
    wiki.write_text(json.dumps(wiki_rows(), ensure_ascii=False), encoding="utf-8")
    sky = tmp_path / "general.jsonl"
    sky.write_text("", encoding="utf-8")
    out = tmp_path / "out"
    run(["n_replay.py", "--wiki-file", str(wiki), "--skypile-file", str(sky),
         "--skypile-ratio", "0.2", "--target-chars", "10000", "--out", str(out)],
        env={"NOVEL_OUT": str(tmp_path), "NOVEL_TOKENIZER": "char"})
    rep = json.load(open(out / "report.json", encoding="utf-8"))
    warn = json.load(open(out / "summary.json", encoding="utf-8"))["warnings"]
    assert rep["chars"] >= 9500
    assert rep["skypile_chars"] == 0
    assert rep["wiki_backfilled_chars"] > 0
    assert rep["achieved_skypile_ratio"] == 0.0
    assert any("0 字节" in w for w in warn)
    assert any("已从维基补足" in w for w in warn)


def test_short_skypile_backfills_and_warns(tmp_path):
    """SkyPile 只有目标的零头：补足到目标，实际占比低于请求值。"""
    wiki = tmp_path / "wiki.json"
    wiki.write_text(json.dumps(wiki_rows(), ensure_ascii=False), encoding="utf-8")
    sky = tmp_path / "sky.jsonl"
    write_jsonl(sky, [{"text": (PARA * 4)[:300]}])   # 300 字，高于 --min-chars 200
    out = tmp_path / "out"
    run(["n_replay.py", "--wiki-file", str(wiki), "--skypile-file", str(sky),
         "--skypile-ratio", "0.2", "--target-chars", "10000", "--out", str(out)],
        env={"NOVEL_OUT": str(tmp_path), "NOVEL_TOKENIZER": "char"})
    rep = json.load(open(out / "report.json", encoding="utf-8"))
    assert rep["chars"] >= 9500
    assert 0 < rep["skypile_chars"] < 2000          # 请求 20% = 2000 字，实际远低于
    assert rep["achieved_skypile_ratio"] < 0.2
    assert rep["wiki_backfilled_chars"] > 0
    assert any("已从维基补足" in w for w in json.load(open(out / "summary.json", encoding="utf-8"))["warnings"])


def test_auto_does_not_override_explicit_file(tmp_path):
    """勾了自动抓取、但显式给了非空文件：用给的文件，不发网络请求。"""
    wiki = tmp_path / "wiki.json"
    wiki.write_text(json.dumps(wiki_rows(), ensure_ascii=False), encoding="utf-8")
    sky = tmp_path / "sky.jsonl"
    write_jsonl(sky, [{"text": (PARA * 3)[:300]} for _ in range(10)])
    out = tmp_path / "out"
    run(["n_replay.py", "--wiki-file", str(wiki), "--skypile-file", str(sky), "--skypile-auto",
         "--skypile-ratio", "0.2", "--target-chars", "10000", "--out", str(out)],
        env={"NOVEL_OUT": str(tmp_path), "NOVEL_TOKENIZER": "char"})
    rep = json.load(open(out / "report.json", encoding="utf-8"))
    assert rep["sources"]["skypile"] == str(sky)
    assert rep["sources"]["skypile_auto"] is False
    assert rep["skypile_chars"] > 0


def test_wiki_too_short_still_fails_with_source_breakdown(tmp_path):
    """维基自己就不够时仍然硬失败，且报错要写清两个来源各多少字。"""
    wiki = tmp_path / "wiki.json"
    wiki.write_text(json.dumps(wiki_rows(n=10, chars=300), ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out"
    p = run(["n_replay.py", "--wiki-file", str(wiki), "--target-chars", "1000000",
             "--out", str(out)], expect=2,
            env={"NOVEL_OUT": str(tmp_path), "NOVEL_TOKENIZER": "char"})
    assert "合格语料只有" in p.stderr or "合格语料只有" in p.stdout
    assert "维基" in (p.stderr + p.stdout) and "SkyPile" in (p.stderr + p.stdout)
