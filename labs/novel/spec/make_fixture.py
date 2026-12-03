#!/usr/bin/env python3
# 生成小说数据闭环的最小测试书（合成文本）和标准答案。同 seed 同输出，不依赖任何第三方库。
# 用法：python make_fixture.py --out fixtures --seed 7 --chapters 12
import argparse
import json
import os
import random

PERSONS = ["林远", "苏晴", "周铁", "陆青", "韩霜", "顾言", "沈砚", "秦月", "魏忠", "柳依", "乔安", "许默"]
ITEMS = ["长剑", "短刀", "铁枪", "玉佩", "酒葫芦", "铜镜", "令牌", "药囊"]
PLACES = ["山门", "镇口", "客栈", "渡口", "古寺", "后山", "城南", "码头", "药铺", "石桥"]
TITLES = ["初见", "夜行", "旧事", "风起", "交锋", "归途", "暗流", "重逢", "断桥", "雨夜", "山雾", "余波"]
SCENERY = [
    "清晨的{loc}笼罩在薄雾里，远处传来几声鸡鸣，街上还没有几个行人。",
    "傍晚时分，{loc}的灯火一盏接一盏亮了起来，风里带着潮湿的草木气味。",
    "雨下了一整夜，{loc}的石板路被冲得发亮，檐角的水珠连成了线。",
]
DIALOG = [
    "「这件事先不要声张。」{p}压低声音说道，{q}沉默片刻，点了点头。",
    "{p}问起往年的旧事，{q}只是摇头，端起茶盏慢慢喝了一口。",
    "{q}把话题岔开，说起了最近的行情，{p}听着，偶尔插上一两句。",
]


class World:
    def __init__(self, rng, names):
        self.rng = rng
        self.p = {n: {"loc": None, "hp": None, "inv": {}, "alive": True} for n in names}
        self.rel = {}
        self.owned = set()

    def alive(self):
        return [n for n, s in self.p.items() if s["alive"]]

    def snapshot(self):
        out = {}
        for n, s in self.p.items():
            out[n] = {"位置": s["loc"], "伤势生死": s["hp"], "持有": dict(s["inv"]),
                    "关系": {o: r for (a, o), r in self.rel.items() if a == n}}
        return out


def fact(entity, field, value, quote, item=None, item_status=None, other=None):
    return {"entity": entity, "field": field, "value": value, "item": item, "item_status": item_status,
            "other_entity": other, "evidence_quote": quote}


def beat_setup(w, p, loc, item):
    w.p[p]["loc"] = loc
    w.p[p]["inv"][item] = "完好"
    w.owned.add(item)
    t = f"{p}原是{loc}一带的闲人，随身带着一件{item}。"
    return t, [fact(p, "位置", loc, f"原是{loc}一带的闲人"), fact(p, "持有", item, f"随身带着一件{item}", item, "完好")]


def beat_move(w, p):
    to = w.rng.choice([x for x in PLACES if x != w.p[p]["loc"]])
    w.p[p]["loc"] = to
    t = f"{p}辞别旧识，一路向东，天黑前赶到了{to}。"
    return t, [fact(p, "位置", to, f"赶到了{to}")]


def beat_injure(w, p, q):
    hp = w.p[p]["hp"]
    if hp in (None, "健康"):
        w.p[p]["hp"] = "轻伤"
        t = f"{q}突然出手，一掌击中{p}的左臂，{p}闷哼一声，受了轻伤。"
        return t, [fact(p, "伤势生死", "轻伤", "受了轻伤")]
    w.p[p]["hp"] = "重伤"
    t = f"{q}再度逼近，一脚踢在{p}的胸口，{p}口吐鲜血，已是重伤。"
    return t, [fact(p, "伤势生死", "重伤", "已是重伤")]


def beat_heal(w, p):
    w.p[p]["hp"] = "健康"
    t = f"{p}服下随身的丹药，调息了一夜，伤势渐渐好转，已无大碍。"
    return t, [fact(p, "伤势生死", "健康", "已无大碍")]


def beat_break(w, p, q, item):
    w.p[p]["inv"][item] = "损毁"
    t = f"{q}一刀劈下，{p}手中的{item}应声而断。"
    return t, [fact(p, "持有", item, f"{p}手中的{item}应声而断", item, "损毁")]


def beat_give(w, p, q, item):
    w.p[p]["inv"][item] = "转交他人"
    w.p[q]["inv"][item] = "完好"
    t = f"{p}从怀里取出{item}，郑重地交给了{q}。"
    return t, [fact(p, "持有", item, f"取出{item}，郑重地交给了{q}", item, "转交他人"),
               fact(q, "持有", item, f"{item}，郑重地交给了{q}", item, "完好")]


def beat_acquire(w, p, item):
    w.p[p]["inv"][item] = "完好"
    w.owned.add(item)
    t = f"{p}在{w.p[p]['loc']}的角落里捡到了一件{item}，擦净了收进行囊。"
    return t, [fact(p, "持有", item, f"捡到了一件{item}", item, "完好")]


def beat_relation(w, p, q, rel):
    w.rel[(p, q)] = rel
    w.rel[(q, p)] = rel
    if rel == "同伴":
        t = f"{p}与{q}在月下对拜三次，结为异姓兄弟。"
        quote = "结为异姓兄弟"
    else:
        t = f"{p}得知真相后与{q}当场翻脸，从此恩断义绝。"
        quote = "从此恩断义绝"
    return t, [fact(p, "关系", rel, quote, other=q), fact(q, "关系", rel, quote, other=p)]


def beat_death(w, p):
    w.p[p]["hp"] = "死亡"
    w.p[p]["alive"] = False
    t = f"{p}胸口中剑，缓缓倒在地上，再无气息。"
    return t, [fact(p, "伤势生死", "死亡", "再无气息")]


def beat_filler(w):
    a = w.alive()
    if w.rng.random() < 0.5 or len(a) < 2:
        loc = w.p[w.rng.choice(a)]["loc"]
        return w.rng.choice(SCENERY).format(loc=loc), []
    p, q = w.rng.sample(a, 2)
    return w.rng.choice(DIALOG).format(p=p, q=q), []


def pick_beat(w):
    r = w.rng
    a = w.alive()
    kinds = ["move"] * 3 + ["injure"] * 2 + ["heal"] + ["break"] * 2 + ["give"] + ["acquire"] + ["relation"] * 2 + ["death"] * 0 + ["filler"] * 5
    if len(a) >= 4 and any(s["hp"] == "重伤" for s in w.p.values() if s["alive"]):
        kinds += ["death"]
    for _ in range(20):
        k = r.choice(kinds)
        if k == "move":
            return beat_move(w, r.choice(a))
        if k == "injure":
            p, q = r.sample(a, 2)
            if w.p[p]["hp"] != "重伤":
                return beat_injure(w, p, q)
        if k == "heal":
            c = [n for n in a if w.p[n]["hp"] in ("轻伤", "重伤")]
            if c:
                return beat_heal(w, r.choice(c))
        if k == "break":
            c = [(n, i) for n in a for i, s in w.p[n]["inv"].items() if s == "完好"]
            if c and len(a) >= 2:
                p, item = r.choice(c)
                q = r.choice([x for x in a if x != p])
                return beat_break(w, p, q, item)
        if k == "give":
            c = [(n, i) for n in a for i, s in w.p[n]["inv"].items() if s == "完好"]
            if c and len(a) >= 2:
                p, item = r.choice(c)
                q = r.choice([x for x in a if x != p])
                if item not in w.p[q]["inv"]:
                    return beat_give(w, p, q, item)
        if k == "acquire":
            free = [i for i in ITEMS if i not in w.owned]
            if free:
                return beat_acquire(w, r.choice(a), r.choice(free))
        if k == "relation":
            p, q = r.sample(a, 2)
            rel = r.choice(["同伴", "敌对"])
            if w.rel.get((p, q)) != rel:
                return beat_relation(w, p, q, rel)
        if k == "death":
            c = [n for n in a if w.p[n]["hp"] == "重伤"]
            if c:
                return beat_death(w, r.choice(c))
        if k == "filler":
            return beat_filler(w)
    return beat_filler(w)


def make_book(book_id, seed, n_chapters):
    rng = random.Random(seed)
    names = rng.sample(PERSONS, 5)
    w = World(rng, names)
    places = rng.sample(PLACES, 5)
    items = rng.sample(ITEMS, 5)
    chapters, facts, snaps = [], [], {}
    for c in range(1, n_chapters + 1):
        paras = []
        title = f"第{c}章 {rng.choice(TITLES)}"
        for i in range(5):
            if c == 1:
                text, fs = beat_setup(w, names[i], places[i], items[i])
            else:
                text, fs = pick_beat(w)
            paras.append(text)
            for f in fs:
                facts.append({"book_id": book_id, "chapter_idx": c, "para_idx": i, **f})
        chapters.append((title, paras))
        snaps[str(c)] = w.snapshot()
    return chapters, facts, snaps


def render(chapters):
    return "\n\n".join(t + "\n\n" + "\n\n".join(p) for t, p in chapters) + "\n"


def make_dup(chapters):
    out = []
    for c, (t, p) in enumerate(chapters, 1):
        p2 = list(p)
        if c == 5 and len(p2) > 3:
            p2.pop(3)  # 精校版删掉一段
        out.append((t + "（精校）", p2))
    return out


GENERAL = [
    "水在一个标准大气压下达到一百摄氏度时会沸腾，海拔越高沸点越低。",
    "光合作用是绿色植物利用阳光把二氧化碳和水合成有机物并释放氧气的过程。",
    "长江是亚洲最长的河流，发源于青藏高原，最终在上海附近流入东海。",
    "算盘是中国古代常用的计算工具，珠子上下拨动可以完成加减乘除。",
    "地球绕太阳公转一周约需三百六十五天，因此每隔四年要设一个闰年。",
    "做饭时先热锅再倒油，可以减少食材粘锅，也能让食物受热更均匀。",
    "图书馆通常按主题给图书编号，读者可以根据索书号在书架上找到想看的书。",
    "春分这一天昼夜几乎等长，此后北半球白天逐渐变长。",
    "电流通过导线时会发热，因此电线的粗细要与用电功率相匹配。",
    "茶叶按发酵程度可以分为绿茶、红茶、乌龙茶等几大类，口味各不相同。",
    "计算机把信息存成二进制数，每一位只能是零或者一。",
    "高铁列车靠电力驱动，在铁轨上平稳运行，大大缩短了城市之间的出行时间。",
]


def make_replay(out, seed, n_lines=300):
    rng = random.Random(seed * 100 + 99)
    d = os.path.join(out, "replay")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "replay.txt"), "w", encoding="utf-8") as f:
        for _ in range(n_lines):
            f.write("".join(rng.sample(GENERAL, 3)) + "\n")


def make_dirty(out, seed):
    # 脏书 d01：用于测试 n1 清洗。注入的问题和清洗后的预期写进 dirty/expected.json。
    chapters, _, _ = make_book("d01", seed * 100 + 9, 12)
    ch = [(t, list(p)) for t, p in chapters]
    ad = "本书由「某某书屋」整理，更多精彩请访问 http://www.example.com 请勿转载"
    ch[2][1].insert(0, ad)                                         # 第3章开头一行广告
    boiler = "求月票求推荐求收藏！"
    for c in (2, 4, 5, 8, 10):                                    # 5 个章节末尾重复同一行样板
        ch[c - 1][1].append(boiler)
    note = "作者的话：今天身体不适，请假一天，明天补更，感谢大家的支持。"
    ch[6] = ("第7章 请假条", [note])                                # 第7章整章是作者的话
    trad = "這座古寺裡的僧人離開了後山，從此再沒有回來。"
    simp = "这座古寺里的僧人离开了后山，从此再没有回来。"
    ch[10][1].append(trad)                                         # 第11章末尾一段繁体
    d = os.path.join(out, "dirty")
    os.makedirs(d, exist_ok=True)
    text = render(ch)
    open(os.path.join(d, "d01.txt"), "w", encoding="utf-8").write(text)
    open(os.path.join(d, "d02.txt"), "wb").write(text.encode("gb18030"))   # 同内容，GB18030 编码
    exp = {"chapters_before": 12, "chapters_after": 11, "removed": {"ad_line": 1, "author_note_chapter": 1, "boilerplate_line": 5},
           "removed_texts": {"ad_line": ad, "author_note_chapter": note, "boilerplate_line": boiler},
           "orig_idx_of_dropped_chapter": 7, "traditional": {"before": trad, "after_opencc_t2s": simp}, "d02_must_equal_d01_after_decode": True}
    json.dump(exp, open(os.path.join(d, "expected.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="fixtures")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--chapters", type=int, default=12)
    a = ap.parse_args()
    spec = [("a01", "A", "断剑系列", 1), ("a01_dup", "A", "断剑系列", None), ("b01", "B_train", "断剑系列", 2),
            ("b02", "B_train", "断剑系列", 3), ("b03", "B_dev", "断剑系列", 4), ("c01", "C_test", "断剑系列", 5)]
    os.makedirs(os.path.join(a.out, "expected"), exist_ok=True)
    rows = ["book_id,title,group,series,file,edition_note"]
    base = {}
    for book_id, group, series, k in spec:
        if k is None:
            chapters, facts, snaps = make_dup(base["a01"][0]), base["a01"][1], base["a01"][2]
            note = "精校版，用于书级去重测试"
        else:
            chapters, facts, snaps = make_book(book_id, a.seed * 100 + k, a.chapters)
            base[book_id] = (chapters, facts, snaps)
            note = ""
        d = os.path.join(a.out, "books", group)
        os.makedirs(d, exist_ok=True)
        rel = f"books/{group}/{book_id}.txt"
        with open(os.path.join(a.out, rel), "w", encoding="utf-8") as f:
            f.write(render(chapters))
        if k is not None:
            with open(os.path.join(a.out, "expected", f"{book_id}_facts.jsonl"), "w", encoding="utf-8") as f:
                for x in facts:
                    f.write(json.dumps(x, ensure_ascii=False) + "\n")
            with open(os.path.join(a.out, "expected", f"{book_id}_state_by_chapter.json"), "w", encoding="utf-8") as f:
                json.dump(snaps, f, ensure_ascii=False, indent=1)
        rows.append(f"{book_id},{book_id},{group},{series},{rel},{note}")
    with open(os.path.join(a.out, "books.csv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    make_dirty(a.out, a.seed)
    make_replay(a.out, a.seed)
    print("ok", a.out)


if __name__ == "__main__":
    main()
