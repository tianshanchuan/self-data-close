"""公共函数，由 spec/n_common_ref.py 落地。行为必须与参考实现一致，由 spec/test_spec.py 验收。"""
import hashlib
import random
import re

# ---------- 文本规范化与 n-gram ----------
def normalize_for_match(text):
    # 去掉所有空白和标点，只留字母数字和汉字；用于去重、去污染、证据引文匹配
    return re.sub(r"[^\w]", "", text)


def char_ngrams(text, n):
    t = normalize_for_match(text)
    return {t[i:i + n] for i in range(max(1, len(t) - n + 1))}


def coverage(chunk_text, held_ngrams, n=8):
    # 去污染覆盖率：训练片段的 n-gram 里，有多大比例出现在留出集的 n-gram 集合中
    g = char_ngrams(chunk_text, n)
    return len(g & held_ngrams) / max(1, len(g))


def compress_ranges(nums):
    """把章序号列表压成可读区间：连续用 a–b，等步长 2 用 a–b(隔2)，单点直接列。"""
    xs = sorted({int(x) for x in nums})
    out, i = [], 0
    while i < len(xs):
        best = None
        for step in (1, 2):
            j = i
            while j + 1 < len(xs) and xs[j + 1] - xs[j] == step:
                j += 1
            need = 1 if step == 1 else 2  # 相邻两章也值得压成 a–b；隔 2 至少三个点才压
            if j - i >= need and (best is None or j > best[1]):
                best = (step, j)
        if best:
            step, j = best
            out.append((xs[i], xs[j], step, j - i + 1))
            i = j + 1
        else:
            out.append((xs[i], xs[i], 1, 1))
            i += 1
    parts = []
    for a, b, step, n in out:
        if n == 1:
            parts.append(str(a))
        elif step == 1:
            parts.append(f"{a}–{b}")
        else:
            parts.append(f"{a}–{b}(隔2)")
    return "、".join(parts)


# ---------- 留出块选取（A 组书） ----------
MIN_CHAPTERS = 10


def pick_block_starts(book_id, n_chapters, val_blocks=2, block_chapters=2, buffer=1):
    # 返回留出块起点（0 起始的章节下标）列表。确定性：只取决于 book_id 和章数。
    # 放不下请求的块数就报错，不允许悄悄少给；章数少于 MIN_CHAPTERS 一律报错（块会挤到开头或结尾）。
    if n_chapters < MIN_CHAPTERS:
        raise ValueError(f"{book_id}: 章数 {n_chapters} 少于 {MIN_CHAPTERS}，不适合留出块")
    lo = int(0.2 * n_chapters)
    hi = int(0.9 * n_chapters) - block_chapters  # 含
    if hi < lo:
        raise ValueError(f"{book_id}: 章数 {n_chapters} 太少，放不下留出块")
    rng = random.Random(int(hashlib.sha256(book_id.encode()).hexdigest()[:8], 16))
    cand = list(range(lo, hi + 1))
    starts = []
    while len(starts) < val_blocks and cand:
        s = rng.choice(cand)
        starts.append(s)
        # 带缓冲的范围 [s-buffer, s+block_chapters+buffer) 不能与新候选的范围相交
        cand = [c for c in cand if c + block_chapters + buffer <= s - buffer or c - buffer >= s + block_chapters + buffer]
    if len(starts) < val_blocks:
        raise ValueError(f"{book_id}: {n_chapters} 章放不下 {val_blocks} 个互不相邻的留出块（块长 {block_chapters}，缓冲 {buffer}）")
    return sorted(starts)


def assign_roles(book_id, group, n_chapters, val_blocks=2, block_chapters=2, buffer=1):
    # 返回每章的 role 列表（下标 0 起）
    if group != "A":
        return [{"B_train": "train", "B_dev": "dev", "C_test": "test", "C_ood": "ood"}[group]] * n_chapters
    roles = ["train"] * n_chapters
    for s in pick_block_starts(book_id, n_chapters, val_blocks, block_chapters, buffer):
        for i in range(max(0, s - buffer), min(n_chapters, s + block_chapters + buffer)):
            roles[i] = "buffer"
        for i in range(s, s + block_chapters):
            roles[i] = "val_block"
    return roles


# ---------- 事件段切分 ----------
SCENE_BREAK = re.compile(r"^(\*{3,}|\* \* \*|[-—=]{3,}|◇+|※+)$")
TRANSITIONS = ("次日", "翌日", "翌晨", "三日后", "数日后", "与此同时", "另一边", "话分两头", "多年以后")
SENT_END = "。！？」』”"


def _split_long(p, n_tokens, max_tokens):
    # 单个段落超过 max_tokens：只在句末标点后切
    out, cur = [], ""
    for ch in p:
        cur += ch
        if ch in SENT_END and n_tokens(cur) >= max_tokens * 0.6:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def split_segment_paragraphs(paragraphs, n_tokens, max_tokens=800, soft_tokens=300, min_tokens=100):
    # paragraphs：一章内按空行切好的段落列表。返回事件段文本列表（段落之间用空行连接）。
    # 规则：只在段落边界切；累计超过 max_tokens 就切；遇到场景分隔符，或以时间/场景转换词开头且已累计不少于
    # soft_tokens，也切；最后一段不足 min_tokens 就并入前一段。
    sep = n_tokens("\n\n")
    segs, cur, cur_t = [], [], 0

    def flush():
        nonlocal cur, cur_t
        if cur:
            segs.append(cur)
        cur, cur_t = [], 0

    for p in paragraphs:
        pieces = _split_long(p, n_tokens, max_tokens) if n_tokens(p) > max_tokens else [p]
        for piece in pieces:
            if SCENE_BREAK.match(piece.strip()):
                flush()
                continue
            pt = n_tokens(piece) + (sep if cur else 0)
            if cur and (cur_t + pt > max_tokens or (piece.startswith(TRANSITIONS) and cur_t >= soft_tokens)):
                flush()
                pt = n_tokens(piece)
            cur.append(piece)
            cur_t += pt
    flush()
    if len(segs) >= 2 and n_tokens("\n\n".join(segs[-1])) < min_tokens:
        segs[-2].extend(segs.pop())
    return segs


def split_segments(paragraphs, n_tokens, max_tokens=800, soft_tokens=300, min_tokens=100):
    return ["\n\n".join(s) for s in split_segment_paragraphs(paragraphs, n_tokens, max_tokens, soft_tokens, min_tokens)]


# ---------- 状态表渲染与解析 ----------
FIELD_ORDER = ["位置", "伤势", "持有", "关系"]


def render_state_table(entities):
    # entities：有序列表，每项 {"name":str, "位置":str|None, "伤势":str|None,
    #   "持有":[(item,status)], "关系":[(other,relation)]}。持有状态为「完好」时不写括号。
    lines = []
    for e in entities:
        parts = [e["name"]]
        if e.get("位置"):
            parts.append(f"位置：{e['位置']}")
        if e.get("伤势"):
            parts.append(f"伤势：{e['伤势']}")
        if e.get("持有"):
            parts.append("持有：" + "、".join(i if s == "完好" else f"{i}（{s}）" for i, s in e["持有"]))
        if e.get("关系"):
            parts.append("关系：" + "、".join(f"{o}（{r}）" for o, r in sorted(e["关系"])))
        lines.append("｜".join(parts))
    return "\n".join(lines)


def parse_state_table(text):
    out = []
    for line in [l for l in text.strip().split("\n") if l.strip()]:
        parts = line.split("｜")
        e = {"name": parts[0], "位置": None, "伤势": None, "持有": [], "关系": []}
        for part in parts[1:]:
            k, _, v = part.partition("：")
            if k in ("位置", "伤势"):
                e[k] = v
            elif k in ("持有", "关系"):
                for it in v.split("、"):
                    m = re.match(r"^(.*?)（(.*)）$", it)
                    if m:
                        e[k].append((m.group(1), m.group(2)))
                    else:
                        e[k].append((it, "完好" if k == "持有" else ""))
        out.append(e)
    return out


# ---------- 账本：事实表 → 某一段结束时的状态 ----------
# 事实行字段：entity, field(位置|伤势生死|持有|关系), value, item, item_status, other_entity,
#            valid_from_seg, valid_to_seg(None 表示至今), agree, uncertain, unresolved
LEDGER_TO_TABLE = {"位置": "位置", "伤势生死": "伤势", "持有": "持有", "关系": "关系"}


def fact_key(f):
    return (f["entity"], f["field"], f.get("item") or f.get("other_entity") or "")


def close_validity(facts):
    # 给按 seg 顺序排好的事实补 valid_to_seg：同一 key 的下一条事实的 valid_from_seg
    last = {}
    for f in sorted(facts, key=lambda x: x["valid_from_seg"]):
        k = fact_key(f)
        if k in last:
            last[k]["valid_to_seg"] = f["valid_from_seg"]
        f["valid_to_seg"] = None
        last[k] = f
    return facts


def state_at(facts, seg_idx):
    # 返回 {entity: {"位置":..,"伤势":..,"持有":{item:status},"关系":{other:rel}}}，只用可信事实
    out = {}
    for f in facts:
        if not f.get("agree", True) or f.get("uncertain") or f.get("unresolved"):
            continue
        if f["valid_from_seg"] > seg_idx or (f.get("valid_to_seg") is not None and seg_idx >= f["valid_to_seg"]):
            continue
        e = out.setdefault(f["entity"], {"位置": None, "伤势": None, "持有": {}, "关系": {}})
        if f["field"] in ("位置", "伤势生死"):
            e[LEDGER_TO_TABLE[f["field"]]] = f["value"]
        elif f["field"] == "持有":
            e["持有"][f["item"]] = f["item_status"]
        elif f["field"] == "关系":
            e["关系"][f["other_entity"]] = f["value"]
    return out


# ---------- 训练窗口打包（CPT） ----------
def char_tokenize(text):
    # 测试用分词器：每个字符一个 token，ID = 码点 + 70000，保证超过 uint16 上限 65535
    return [ord(c) + 70000 for c in text]


EOS_TEST = 1


def build_streams(chapters, roles):
    # chapters：[(title, text)]。把连续的 train 章节拼成一条流（章之间空一行，标题保留）；遇到非 train 章就断开
    streams, cur = [], []
    for (title, text), r in zip(chapters, roles):
        if r == "train":
            cur.append(title + "\n\n" + text)
        elif cur:
            streams.append("\n\n".join(cur)); cur = []
    if cur:
        streams.append("\n\n".join(cur))
    return streams


def pack_windows(streams, tokenize, eos_id, ctx, epoch):
    # 第 epoch 轮：每条流末尾补 EOS，丢掉开头 epoch*(ctx//3) 个 token，再按 ctx 切不重叠窗口，尾部不足一个窗口的丢弃
    offset = epoch * (ctx // 3)
    wins = []
    for s in streams:
        ids = (tokenize(s) + [eos_id])[offset:]
        for i in range(len(ids) // ctx):
            wins.append(ids[i * ctx:(i + 1) * ctx])
    return wins


# ---------- SFT 样本：提示、补全、标签对齐 ----------
def build_prompt(entities, window_text, action, with_state=True):
    head = f"【状态表】\n{render_state_table(entities)}\n" if with_state else ""
    return f"{head}【前文】{window_text}\n【动作】{action}\n"


def build_completion(narrative, entities):
    return f"【续写】\n{narrative}\n【新状态表】\n{render_state_table(entities)}"


def parse_completion(text):
    m = re.search(r"【续写】(.*?)【新状态表】(.*)$", text, re.S)
    if not m:
        return None
    return {"narrative": m.group(1).strip(), "entities": parse_state_table(m.group(2))}


def build_sft_example(prompt_ids, completion_ids):
    # HF 约定：labels 与 input_ids 同位置，模型内部自己右移一位算损失。prompt 部分全部 -100。
    # 注意：如果自己手写损失，必须显式移位：logits[:, :-1] 对 labels[:, 1:]。不移位，模型直接抄答案，准确率虚高到 1.0。
    ids = list(prompt_ids) + list(completion_ids)
    labels = [-100] * len(prompt_ids) + list(completion_ids)
    return ids, labels


def score_trap_field(expected, entities):
    # expected：{"entity","field"(位置|伤势|持有|关系),"item"(持有/关系用),"must_equal"}
    for e in entities:
        if e["name"] != expected["entity"]:
            continue
        f = expected["field"]
        if f in ("位置", "伤势"):
            return e[f] == expected["must_equal"]
        return dict(e[f]).get(expected.get("item")) == expected["must_equal"]
    return False


def leak_rate(x, y):
    # 训练循环里 loss 实际比较的是 model(x)[t] 与 y[t]；统计 y[t] 不是 -100 的位置里 x[t]==y[t] 的比例。
    # 比例高说明答案就在输入里（标签没有右移）。所有训练脚本在开训前对真实批次调用它，高于 0.2 就退出。
    pairs = [(a, b) for a, b in zip(x, y) if b != -100]
    return sum(a == b for a, b in pairs) / max(1, len(pairs))


def paired_bootstrap(a, b, n_boot=1000, seed=0):
    # a、b：同一批题目上两组的 0/1 判对数组（按题目一一对应）。返回 (差值 b-a, 2.5% 分位, 97.5% 分位)。
    # 每次重抽样同时抽中两组的同一批题目，所以只反映题目难度之外的差异；用 numpy 的 default_rng(seed)，固定种子可复现。
    import numpy as np
    rng = np.random.default_rng(seed)
    a, b = np.asarray(a, float), np.asarray(b, float)
    n = len(a)
    idx = rng.integers(0, n, size=(n_boot, n))
    diffs = b[idx].mean(axis=1) - a[idx].mean(axis=1)
    return float(b.mean() - a.mean()), float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))
