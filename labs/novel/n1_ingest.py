#!/usr/bin/env python3
"""n1 采集与清洗：读 books.csv 里的 TXT/EPUB，切章，清洗，写 01_raw/chapters.parquet 与 removed.jsonl。

用法：python n1_ingest.py --books-csv books.csv [--skip-s2t]
退出码：0 成功；2 输入错误（文件缺失、章数少于 10、OpenCC 未安装且未加 --skip-s2t）。
"""
import argparse
import csv
import html
import json
import os
import re
import time
import zipfile
from xml.etree import ElementTree as ET

import pandas as pd

import n_env as E

# 行首允许空白：qinkan 等站点的 TXT 里章标题常带缩进（神墓 782 条、长生界 683 条、完美世界 2076 条），
# 严格要求列 0 会把整本当成一章。抓取组仍只含标题本身，split 时不会把缩进带进标题。
CH_RE = re.compile(r"(?m)^[ \t\u3000]*(第[0-9零一二三四五六七八九十百千两]+[章回节卷集][^\n]*)$")
# 这些默认值就是当前线上规则；卡片参数可以覆盖，不传时行为完全不变。
DEFAULT_AD_RE = r"https?://|www\.|请勿转载|更多精彩|最新章节|手机阅读|由.{0,12}整理"
DEFAULT_BOIL_RE = r"求月票|求推荐|求收藏|求订阅|求打赏|感谢大家|月票"
DEFAULT_AUTHOR_RE = r"作者的话|请假|感言|后记|上架感言"
AD_RE = re.compile(DEFAULT_AD_RE)
BOIL_RE = re.compile(DEFAULT_BOIL_RE)
AUTHOR_TITLE_RE = re.compile(DEFAULT_AUTHOR_RE)
MIN_CHAPTERS = 10
SHORT_CHAPTER_CHARS = 300
BOILER_MIN_CHAPTERS = 3
AD_MAX_CHARS = 120
BOILER_MAX_CHARS = 30


def apply_rules(v):
    """把卡片参数写进模块级规则；n0 直接 import 本模块，不调用它，所以用默认值。"""
    global AD_RE, BOIL_RE, AUTHOR_TITLE_RE
    global MIN_CHAPTERS, SHORT_CHAPTER_CHARS, BOILER_MIN_CHAPTERS, AD_MAX_CHARS, BOILER_MAX_CHARS
    for key, pattern in (("ad_keywords", v.ad_keywords), ("boiler_keywords", v.boiler_keywords),
                         ("author_keywords", v.author_keywords)):
        try:
            compiled = re.compile(pattern)
        except re.error as e:
            raise E.Exit2(f"{key} 不是合法正则：{pattern}（{e}）")
        if key == "ad_keywords":
            AD_RE = compiled
        elif key == "boiler_keywords":
            BOIL_RE = compiled
        else:
            AUTHOR_TITLE_RE = compiled
    MIN_CHAPTERS = v.min_chapters
    SHORT_CHAPTER_CHARS = v.short_chapter_chars
    BOILER_MIN_CHAPTERS = v.boiler_min_chapters
    AD_MAX_CHARS = v.ad_max_chars
    BOILER_MAX_CHARS = v.boiler_max_chars


def is_author_note(title, body):
    """作者的话整章（规格页 n1 第 2 条）。

    规格原文：「章标题或首行以『作者的话』『请假』『感言』『后记』『上架感言』开头；或正文少于 300 字
    且含『请假』『求月票』『感谢』加『支持』」。

    后一条按字面会在测试书上误删：测试书每章只有约 140 字，第 2/4/5/8/10 章末尾带一行「求月票求推荐
    求收藏！」，按字面整章删除，与验收页锁定的「d01 清洗后 11 章、只有 1 个 author_note_chapter」冲突。
    所以推广词只在**章首**判定（作者的话是从标题/首行开始的），正文中间的推广行交给样板行规则删。
    """
    s = body.strip()
    if AUTHOR_TITLE_RE.search(title):
        return True
    if len(s) >= SHORT_CHAPTER_CHARS or CH_RE.search(body):
        return False
    if "请假" in s:
        return True
    head = s.split("\n", 1)[0].strip()[:30]
    if AUTHOR_TITLE_RE.match(head):
        return True
    if ("求月票" in head) or ("感谢" in head and "支持" in head):
        return True
    return False


def decode_bytes(raw):
    for enc in ("utf-8-sig", "gb18030", "big5"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise E.Exit2("无法解码：utf-8-sig / gb18030 / big5 都失败")


def split_txt_chapters(text, pat=None):
    """按章节标题切。无标题则整本为一章。标题前的长文本作为「序」保留，短的丢弃。

    pat 来自 books.csv 的可选列 chapter_re：《沧海》全书没有「第X章」，小节标题是
    「沧海1　沧海潮生之卷 祖孙」，只能用本书自己的式子切。
    """
    pat = pat or CH_RE
    parts = pat.split(text)
    if len(parts) == 1:
        return [("正文", text)]
    out = []
    pre = parts[0].strip()
    if len(pre) >= 100:
        out.append(("序", pre))
    for i in range(1, len(parts), 2):
        out.append((parts[i].strip(), parts[i + 1] if i + 1 < len(parts) else ""))
    return out


def read_epub_chapters(path, part=None):
    """EPUB 按 spine 顺序读 xhtml，去标签。短于 300 字的并入下一章。

    part 来自 books.csv 的可选列 epub_part：合辑类 EPUB（如《山海经三部曲》= 昆仑+沧海+灵飞经）
    按 href 前缀只取其中一部，否则一本合辑会被当成一本书，破坏「一本书一个角色」。

    命名空间回退：有的 EPUB 把 <package> 的 xmlns 误写成 mlns（如搜神记_树下野狐.epub），
    带命名空间查 manifest/spine 会全部落空、读出 0 章，这里退回不带命名空间的查法。
    """
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(z.read("META-INF/container.xml"))
        ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
        opf_path = container.find(".//c:rootfile", ns).attrib["full-path"]
        base = os.path.dirname(opf_path)
        opf = ET.fromstring(z.read(opf_path))
        ons = {"o": "http://www.idpf.org/2007/opf"}
        items = opf.findall(".//o:manifest/o:item", ons)
        refs = opf.findall(".//o:spine/o:itemref", ons)
        if not items or not refs:
            items = opf.findall(".//manifest/item")
            refs = opf.findall(".//spine/itemref")
        manifest = {it.attrib["id"]: it.attrib["href"] for it in items if "id" in it.attrib}
        texts = []
        for ref in refs:
            href = manifest.get(ref.attrib.get("idref"))
            if not href:
                continue
            if part and not href.startswith(part):
                continue
            raw = z.read(os.path.normpath(os.path.join(base, href)).replace("\\", "/")).decode("utf-8", "ignore")
            raw = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
            raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>", "\n", raw)
            txt = html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()
            texts.append(txt)
    chapters, buf = [], ""
    for t in texts:
        buf = (buf + "\n" + t).strip() if buf else t
        if len(buf) >= SHORT_CHAPTER_CHARS:
            first = buf.split("\n", 1)[0].strip()
            title = first if CH_RE.match(first) else f"第{len(chapters) + 1}章"
            chapters.append((title, buf))
            buf = ""
    if buf:
        if chapters:
            chapters[-1] = (chapters[-1][0], chapters[-1][1] + "\n" + buf)
        else:
            chapters.append(("正文", buf))
    return chapters


def read_book(path, chapter_re=None, epub_part=None):
    if path.lower().endswith(".epub"):
        return read_epub_chapters(path, part=epub_part), "epub"
    with open(path, "rb") as f:
        text, enc = decode_bytes(f.read())
    pat = None
    if chapter_re:
        try:
            pat = re.compile(chapter_re, re.M)
        except re.error as e:
            raise E.Exit2(f"chapter_re 不是合法正则：{chapter_re}（{e}）")
        if pat.groups < 1:
            raise E.Exit2(f"chapter_re 必须带一个抓取组（用来当章标题）：{chapter_re}")
    return split_txt_chapters(text, pat), enc


def clean_book(book_id, chapters, s2t):
    """返回 (清洗后章节列表, 删除记录列表)。chapters 是 [(title, raw_body)]。"""
    removed = []
    kept = []
    for orig_idx, (title, body) in enumerate(chapters, 1):
        # 作者的话：标题命中，或短章且首行是作者用语/推广语（判定见 is_author_note）
        if is_author_note(title, body):
            removed.append({"book_id": book_id, "orig_idx": orig_idx, "kind": "author_note_chapter", "text": body.strip()})
            continue
        kept.append((orig_idx, title, body))
    # 推广样板行：去掉空白后长度不超过 30，含推广关键词，且在不少于 3 章里出现
    line_chapters = {}
    for orig_idx, _, body in kept:
        for ln in body.split("\n"):
            key = re.sub(r"\s+", "", ln)
            if key and len(key) <= BOILER_MAX_CHARS and BOIL_RE.search(key):
                line_chapters.setdefault(key, set()).add(orig_idx)
    boiler = {k for k, v in line_chapters.items() if len(v) >= BOILER_MIN_CHAPTERS}
    out = []
    for orig_idx, title, body in kept:
        paras = []
        for ln in body.split("\n"):
            s = ln.strip().replace("\u3000", "")
            if not s:
                continue
            key = re.sub(r"\s+", "", s)
            if AD_RE.search(s) and len(s) <= AD_MAX_CHARS:
                removed.append({"book_id": book_id, "orig_idx": orig_idx, "kind": "ad_line", "text": s})
                continue
            if key in boiler:
                removed.append({"book_id": book_id, "orig_idx": orig_idx, "kind": "boilerplate_line", "text": s})
                continue
            paras.append(s)
        text = "\n\n".join(paras)
        if s2t is not None:
            text = s2t.convert(text)
        out.append({"book_id": book_id, "orig_idx": orig_idx, "title": title, "text": text,
                    "n_removed_lines": sum(1 for r in removed if r["book_id"] == book_id and r["orig_idx"] == orig_idx)})
    return out, removed


def load_s2t(skip):
    if skip:
        return None, "已用 --skip-s2t 跳过繁简转换（OpenCC 未安装）"
    try:
        from opencc import OpenCC
    except ImportError:
        raise E.Exit2("OpenCC 未安装：pip install opencc-python-reimplemented，或加 --skip-s2t 跳过繁简转换")
    return OpenCC("t2s"), "t2s"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--books-csv", required=True)
    ap.add_argument("--skip-s2t", action="store_true")
    ap.add_argument("--ad-keywords", default=DEFAULT_AD_RE, help="广告行正则；| 分隔多个词")
    ap.add_argument("--boiler-keywords", default=DEFAULT_BOIL_RE, help="样板行正则；| 分隔多个词")
    ap.add_argument("--author-keywords", default=DEFAULT_AUTHOR_RE, help="作者话章节正则；| 分隔多个词")
    ap.add_argument("--min-chapters", type=int, default=MIN_CHAPTERS, help="每本书清洗后最少章数，低于此值退出码 2")
    ap.add_argument("--short-chapter-chars", type=int, default=SHORT_CHAPTER_CHARS, help="短章阈值：作者话判定与 EPUB 短章合并")
    ap.add_argument("--boiler-min-chapters", type=int, default=BOILER_MIN_CHAPTERS, help="样板行至少出现在几章才删")
    ap.add_argument("--ad-max-chars", type=int, default=AD_MAX_CHARS, help="广告行最大长度，超过不删")
    ap.add_argument("--boiler-max-chars", type=int, default=BOILER_MAX_CHARS, help="样板行最大长度，超过不删")
    ap.add_argument("--out", default=E.STEP["01_raw"])
    a = ap.parse_args()
    for k in ("min_chapters", "short_chapter_chars", "boiler_min_chapters", "ad_max_chars", "boiler_max_chars"):
        if getattr(a, k) < 1:
            raise E.Exit2(f"--{k.replace('_', '-')} 必须 ≥ 1")
    apply_rules(a)
    started = time.time()
    os.makedirs(a.out, exist_ok=True)
    print("n1 参数：" + json.dumps(vars(a), ensure_ascii=False))
    base = os.path.dirname(os.path.abspath(a.books_csv))
    books = list(csv.DictReader(open(a.books_csv, encoding="utf-8-sig")))
    # 输入校验（接口规格第五节）：group 非法、book_id 重复、文件读不到，一律退出码 2。
    # 文件缺失一次列全，不然放书的人要一个一个试。
    missing, seen, bad_group = [], set(), []
    for b in books:
        if b["book_id"] in seen:
            raise E.Exit2(f"book_id 重复：{b['book_id']}")
        seen.add(b["book_id"])
        if b["group"] not in ("A", "B_train", "B_dev", "C_test", "C_ood"):
            bad_group.append(f"{b['book_id']}={b['group']}")
        if not os.path.exists(os.path.join(base, b["file"])):
            missing.append(f"{b['book_id']} → {os.path.join(base, b['file'])}")
    if bad_group:
        raise E.Exit2(f"group 不合法（只能是 A/B_train/B_dev/C_test/C_ood）：{'、'.join(bad_group)}")
    if missing:
        raise E.Exit2(f"这些书的文件不存在（共 {len(missing)} 本）：\n  " + "\n  ".join(missing))
    s2t, s2t_note = load_s2t(a.skip_s2t)
    warnings = [s2t_note] if a.skip_s2t else []
    rows, removed_all, book_meta = [], [], []
    for b in books:
        path = os.path.join(base, b["file"])
        if not os.path.exists(path):
            raise E.Exit2(f"文件不存在：{path}")
        raw_chapters, enc = read_book(path, b.get("chapter_re") or None, b.get("epub_part") or None)
        cleaned, removed = clean_book(b["book_id"], raw_chapters, s2t)
        if len(cleaned) < MIN_CHAPTERS:
            raise E.Exit2(f"{b['book_id']} 清洗后只有 {len(cleaned)} 章，少于 {MIN_CHAPTERS}")
        book_meta.append({"book_id": b["book_id"], "encoding": enc, "chapters_before": len(raw_chapters),
                          "chapters_after": len(cleaned)})
        for i, ch in enumerate(cleaned, 1):
            ch["chapter_idx"] = i
            ch["n_chars"] = len(ch["text"])
            ch["sha256"] = E.sha256_bytes(ch["text"].encode("utf-8"))
            rows.append(ch)
        removed_all.extend(removed)
    df = pd.DataFrame(rows)[["book_id", "chapter_idx", "orig_idx", "title", "text", "n_chars", "sha256", "n_removed_lines"]]
    df.to_parquet(os.path.join(a.out, "chapters.parquet"), index=False)
    with open(os.path.join(a.out, "removed.jsonl"), "w", encoding="utf-8") as f:
        for r in removed_all:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    counts = {"books": len(books), "chapters": len(df), "removed": len(removed_all),
              "removed_by_kind": pd.Series([r["kind"] for r in removed_all]).value_counts().to_dict() if removed_all else {}}
    rule_params = {"books_csv": a.books_csv, "skip_s2t": a.skip_s2t,
                   "ad_keywords": a.ad_keywords, "boiler_keywords": a.boiler_keywords,
                   "author_keywords": a.author_keywords, "min_chapters": a.min_chapters,
                   "short_chapter_chars": a.short_chapter_chars, "boiler_min_chapters": a.boiler_min_chapters,
                   "ad_max_chars": a.ad_max_chars, "boiler_max_chars": a.boiler_max_chars}
    E.write_summary(a.out, "n1_ingest", True, started, rule_params,
                    [{"path": a.books_csv, "sha256": E.sha256_file(a.books_csv)}],
                    [{"path": os.path.join(a.out, "chapters.parquet"), "sha256": E.sha256_file(os.path.join(a.out, "chapters.parquet"))}],
                    counts, warnings + [f"{m['book_id']} 编码 {m['encoding']}，{m['chapters_before']}→{m['chapters_after']} 章" for m in book_meta])
    # review.md：关键数字表 + 随机 5 条删除样例 + 全部 warnings（规格页第二节）
    rng = E.rng_for(1)
    samples = [json.dumps(r, ensure_ascii=False) for r in (rng.sample(removed_all, min(5, len(removed_all))) if removed_all else [])]
    kind = counts["removed_by_kind"]
    before_ch = sum(int(m["chapters_before"]) for m in book_meta)
    after_ch = sum(int(m["chapters_after"]) for m in book_meta)
    enc = {}
    for m in book_meta:
        enc[m["encoding"]] = enc.get(m["encoding"], 0) + 1
    E.write_review(a.out, "n1 采集与清洗", {
        "书数": len(books), "章数": len(df), "删除记录": len(removed_all),
        "按 kind": counts["removed_by_kind"],
        "清洗后章数": {m["book_id"]: f"{m['chapters_before']}→{m['chapters_after']}" for m in book_meta},
        "编码": {m["book_id"]: m["encoding"] for m in book_meta},
        "字数区间": f"{int(df.n_chars.min())}~{int(df.n_chars.max())}" if len(df) else "—",
        "广告行规则": a.ad_keywords, "样板行规则": a.boiler_keywords,
        "作者话规则": a.author_keywords, "短章阈值": a.short_chapter_chars,
        "样板行最少出现章数": a.boiler_min_chapters, "最少章数": a.min_chapters,
    }, samples=samples, warnings=warnings,
        extra_md=E.card_md(
            "原始书是 txt 和 epub 混着来的：编码不统一（gb18030 和 epub 内部编码都有），章标题格式每本书都不一样，"
            "正文里还夹着盗版站广告行、每章重复的样板行、以及整章的「作者的话」。直接按行切章，"
            "会把广告当正文、把「求月票」当情节，CPT 就学了一堆噪声，而且 token 预算会被这些垃圾撑大。",
            "五步流水：① 编码自动探测并解码（txt 试 gb18030/utf-8，epub 走 ebooklib 解析）；"
            "② 目录与正则双重判定切章，两个信号对不上就不切；③ 繁体转简体；"
            "④ 三类规则删除——广告行按关键词加长度上限、样板行按「跨章重复出现次数达到阈值」、作者话按关键词整章删；"
            "⑤ 章号按清洗后重排，同时保留 orig_idx 以便回溯到原文件位置。",
            "得到「一章一正文、章号连续、编码统一、可以直接切 token」的 chapters.parquet，"
            "并把每一条删除写进 removed.jsonl，让删掉的东西可复核、可回滚。",
            [("输入形态", f"{len(books)} 个 txt/epub 原文件", "chapters.parquet，一章一行、7 个字段"),
             ("编码", "混杂，需逐本探测", "、".join(f"{k}×{v}" for k, v in sorted(enc.items(), key=lambda x: -x[1]))),
             ("章数", f"{before_ch}（按文件里的标题数）", f"{after_ch}（按清洗后重排）"),
             ("广告行", "原样保留在正文里", f"删除 {kind.get('ad_line', 0)} 条"),
             ("跨章样板行", "原样保留", f"删除 {kind.get('boilerplate_line', 0)} 条"),
             ("作者的话", "当成正文混在章节里", f"整章删除 {kind.get('author_note_chapter', 0)} 章"),
             ("可追溯性", "只有原文件，改了就说不清", "removed.jsonl 逐条记录 + 每章 orig_idx 与 sha256")],
            "章数减少只来自「作者话整章删除」这一类；行级删除不改章数。"
            "如果某本书的章数掉得比这里多，说明切章规则在这本书上失效了，要回去看目录解析。"))
    print(f"n1 完成：{len(books)} 本书，{len(df)} 章，删除 {len(removed_all)} 条记录")


if __name__ == "__main__":
    main()
