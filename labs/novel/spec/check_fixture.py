#!/usr/bin/env python3
# 测试书自检：(1) 回放 facts 必须还原每章末状态；(2) 每条证据引文是对应段落的子串且不超过 40 字；
# (3) 死亡的人物之后不再出现；(4) 不同书之间章节的字符 5-gram Jaccard 低于 0.5；精校版 a01_dup 与 a01：11 章逐字相同（Jaccard=1），第 5 章被删一段（0.5 到 0.9 之间，章节级阈值 0.8 抓不到），整本合并后的书级 Jaccard 高于 0.9。
import csv, json, os, re, sys
root = sys.argv[1] if len(sys.argv) > 1 else "fixtures"

def load_chapters(path):
    text = open(path, encoding="utf-8").read().strip()
    parts = re.split(r"(?m)^(第\d+章 .*)$", text)
    chs, i = [], 1
    while i < len(parts):
        title, body = parts[i], parts[i + 1]
        chs.append((title, [p for p in body.strip().split("\n\n") if p]))
        i += 2
    return chs

def shingles(t, n=5):
    t = re.sub(r"[^\w]", "", t)
    return {t[i:i + n] for i in range(max(1, len(t) - n + 1))}

def jac(a, b):
    return len(a & b) / max(1, len(a | b))

bad = 0
books = list(csv.DictReader(open(os.path.join(root, "books.csv"), encoding="utf-8")))
chap = {b["book_id"]: load_chapters(os.path.join(root, b["file"])) for b in books}

for b in books:
    bid = b["book_id"]
    fp = os.path.join(root, "expected", f"{bid}_facts.jsonl")
    if not os.path.exists(fp):
        continue
    facts = [json.loads(l) for l in open(fp, encoding="utf-8")]
    snaps = json.load(open(os.path.join(root, "expected", f"{bid}_state_by_chapter.json"), encoding="utf-8"))
    st = {}
    cur = lambda n: st.setdefault(n, {"位置": None, "伤势生死": None, "持有": {}, "关系": {}})
    dead_at = {}
    for c in range(1, len(snaps) + 1):
        for f in [x for x in facts if x["chapter_idx"] == c]:
            para = chap[bid][c - 1][1][f["para_idx"]]
            if f["evidence_quote"] not in para or len(f["evidence_quote"]) > 40:
                bad += 1; print("EVIDENCE", bid, c, f["para_idx"], f["evidence_quote"])
            e = cur(f["entity"])
            if f["entity"] in dead_at and dead_at[f["entity"]] < c:
                bad += 1; print("AFTER_DEATH", bid, c, f["entity"])
            if f["field"] == "位置": e["位置"] = f["value"]
            elif f["field"] == "伤势生死":
                e["伤势生死"] = f["value"]
                if f["value"] == "死亡": dead_at[f["entity"]] = c
            elif f["field"] == "持有": e["持有"][f["item"]] = f["item_status"]
            elif f["field"] == "关系": e["关系"][f["other_entity"]] = f["value"]
        for n, want in snaps[str(c)].items():
            if cur(n) != want:
                bad += 1; print("REPLAY", bid, c, n)
    # 死亡之后的段落里不能出现该人物
    for n, c0 in dead_at.items():
        for c in range(c0 + 1, len(chap[bid]) + 1):
            if any(n in p for p in chap[bid][c - 1][1]):
                bad += 1; print("MENTION_AFTER_DEATH", bid, c, n)

# 跨书相似度（章节级，同序号章节两两比较，取最大值）
ids = [b["book_id"] for b in books]
mx_other, dup_list = 0.0, []
for i, a in enumerate(ids):
    for b in ids[i + 1:]:
        for c in range(min(len(chap[a]), len(chap[b]))):
            ja = shingles("".join(chap[a][c][1])); jb = shingles("".join(chap[b][c][1]))
            j = jac(ja, jb)
            if {a, b} == {"a01", "a01_dup"}:
                dup_list.append(j)
            else:
                mx_other = max(mx_other, j)
print(f"distinct books: max chapter Jaccard = {mx_other:.3f} (need < 0.5)")
same = sum(1 for j in dup_list if j >= 0.999)
odd = [round(j, 3) for j in dup_list if j < 0.999]
whole = jac(shingles("".join("".join(p) for _, p in chap["a01"])), shingles("".join("".join(p) for _, p in chap["a01_dup"])))
print(f"a01 vs a01_dup: identical chapters = {same}/12 (need 11); edited chapter Jaccard = {odd} (need one value in 0.5-0.9); book-level Jaccard = {whole:.3f} (need > 0.9)")
if mx_other >= 0.5: bad += 1
if same != 11 or len(odd) != 1 or not (0.5 < odd[0] < 0.9) or whole <= 0.9: bad += 1
print("check failures:", bad)
sys.exit(1 if bad else 0)
