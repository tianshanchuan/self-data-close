#!/usr/bin/env python3
"""n0 环境自检与基座基线。

做四件事：
1. 实测分词器字/token 比，据此估算每本书 token 数。
2. 基座困惑度（每本书 20 个 CTX 长片段）与知识探针答对率（P9 出题）。
3. 通用能力基线（CMMLU）：按 --cmmlu-n 自动备题，再按题数抽样打分，不需要手动传题库文件。
4. 环境自检：torch / transformers / 设备 / flash-attn / bitsandbytes / 湖仓 / Qwen3 能否加载。

题库来源：公开数据集 haonan-li/cmmlu 的 test 部分（67 个学科、约 1.1 万题），
经 HF_ENDPOINT 镜像（默认 https://hf-mirror.com）下载到 <out>/cmmlu_source/，
解压后抽 --cmmlu-n 条写进 <out>/cmmlu_subset.jsonl。已有子集且题数够就直接用，不重复下载。
所有阶段都打印进度并强制按行刷新，平台日志里能实时看到。

用法：
  python n0_check.py --books-csv books.csv --probe-n 50 --cmmlu-n 500 [--smoke]
  python n0_check.py --books-csv books.csv --no-model --probe-model mock   # 只校验流程，不加载模型

退出码：0 成功；1 基座加载失败（第一个要确认的风险）；2 输入错误。
--no-model 时不加载模型，env.qwen3_loads 写 null，不因模型失败退出。
"""
import argparse
import csv
import json
import os
import random
import socket
import sys
import time
import urllib.request
import zipfile

import n_env as E
import n1_ingest as I
from n_llm import LLM, NotConfigured

# 模型已下载到本地缓存；transformers 5.x 加载分词器时会额外去 Hub 列仓库模板，
# 代理不通就报 502 Bad Gateway，导致明明有本地文件却加载失败。
# 默认走离线模式读缓存；确实要联网下载时设 HF_HUB_OFFLINE=0 覆盖。
os.environ.setdefault("HF_HUB_OFFLINE", "1")

PPL_FRAGMENTS = 20
FRAGMENT_CHAPTERS = 20
QUESTIONS_PER_CHAPTER = 3
TRINO_PORT = 8080


def detect_device():
    """返回 (device, torch 模块或 None)。"""
    try:
        import torch
    except Exception:  # noqa: BLE001
        return "cpu", None
    if torch.cuda.is_available():
        return "cuda", torch
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps", torch
    return "cpu", torch


def lake_reachable():
    """湖仓连通性：Trino 端口能建 TCP 连接即认为可达（不查询，避免依赖凭据）。"""
    host = os.environ.get("TRINO_HOST", "127.0.0.1")
    port = int(os.environ.get("TRINO_PORT", str(TRINO_PORT)))
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def load_model(model_name, smoke):
    """加载基座。失败不抛异常，返回 (model, tok, err)，由 main 决定退出码。"""
    try:
        import torch  # noqa: F401
        from transformers import AutoModelForCausalLM, AutoTokenizer
    except Exception as e:  # noqa: BLE001
        return None, None, f"import transformers 失败：{e}"
    try:
        tok = AutoTokenizer.from_pretrained(model_name)
        model = AutoModelForCausalLM.from_pretrained(model_name, dtype="auto" if not smoke else None)
        model.eval()
        return model, tok, None
    except Exception as e:  # noqa: BLE001
        return None, None, f"加载 {model_name} 失败：{type(e).__name__}: {e}"


def ppl_of(model, tok, text, ctx, device):
    """把 text 截成若干 ctx 长片段，算平均 token 负对数似然再取指数。

    分段编码：整本前 20 章一次 encode 会有 20 万 token，超过模型的
    max_position_embeddings（0.6B 是 131072），transformers 会报
    "Token indices sequence length is longer..."。虽然实际送进模型的
    只有 ctx 长的切片、不会真的越界，但警告本身吓人，所以先按字符粗切
    再逐片 encode，每片约 2*ctx 字符，远低于模型上限。
    """
    import torch
    step = max(512, ctx * 2)
    ids = []
    for i in range(0, len(text), step):
        ids.extend(tok.encode(text[i:i + step], add_special_tokens=False))
        if len(ids) >= ctx * PPL_FRAGMENTS:
            break
    if len(ids) < 8:
        return None
    chunks = [ids[i:i + ctx] for i in range(0, len(ids), ctx) if len(ids[i:i + ctx]) >= 8][:PPL_FRAGMENTS]
    nll, ntok = 0.0, 0
    with torch.no_grad():
        for c in chunks:
            x = torch.tensor([c], device=device)
            # HF 的 CausalLM 在内部自己做一次标签左移（logits[:, :-1] 对 labels[:, 1:]）。
            # 这里必须把完整窗口当 labels 传进去；若先手工切成 x=c[:-1]、y=c[1:] 再传，
            # 等于移了两次位，模型被迫用 t 位置的 logits 预测 t+2 的字，困惑度会虚高到几千。
            out = model(x, labels=x)
            nll += float(out.loss) * (len(c) - 1)
            ntok += len(c) - 1
    return float(__import__("math").exp(nll / max(1, ntok))) if ntok else None


def ask_probe(model, tok, title, question, device, max_new=24):
    """按 P9 的固定提问格式问基座，返回回答文本。"""
    import torch
    from prompts import PROBE_ASK, render
    prompt = render("probe_ask", {"title": title, "question": question})
    ids = tok.encode(prompt, add_special_tokens=False)
    with torch.no_grad():
        out = model.generate(torch.tensor([ids], device=device), max_new_tokens=max_new, do_sample=False,
                             pad_token_id=tok.eos_token_id)
    return tok.decode(out[0][len(ids):], skip_special_tokens=True)


def mock_probe_fn():
    """测试用探针：从章节里取一段连续原文当引文，答案取引文前 4 个字。
    只保证格式合法（引文是原文子串、答案在引文里、答案不出现在问题里），不代表探针质量。"""

    def fn(kind, values):
        text = values["chapter_text"]
        clauses = [c for c in text.replace("\n", "。").split("。") if len(c.strip()) >= 8]
        items = []
        for c in clauses[:QUESTIONS_PER_CHAPTER]:
            quote = c.strip()[:20]
            ans = quote[:4]
            items.append({"question": f"这段文字开头写到的四个字是什么？", "answer": ans, "source_quote": quote})
        return {"items": items}
    return fn


def validate_probes(items, chapter_text):
    """程序校验：source_quote 是章节子串且含 answer；answer 不出现在 question 里。"""
    ok = []
    for it in items:
        q, a, s = str(it.get("question", "")).strip(), str(it.get("answer", "")).strip(), str(it.get("source_quote", "")).strip()
        if not q or not a or not s:
            continue
        if len(a) > 8 or a not in s or s not in chapter_text or a in q:
            continue
        ok.append({"question": q, "answer": a, "source_quote": s})
    return ok


def load_cmmlu(path, n, rng):
    """CMMLU 抽样子集。文件格式：每行 {"question","A","B","C","D","answer"}，或 {"question","answer"}。"""
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    rng.shuffle(rows)
    return rows[:n]


CMMLU_REPO = "haonan-li/cmmlu"
CMMLU_ARCHIVE = "cmmlu_v1_0_1.zip"
CMMLU_SUBSET = "cmmlu_subset.jsonl"


def ensure_cmmlu_subset(out, n):
    """确保 <out>/cmmlu_subset.jsonl 至少有 n 题；不够就下载公开题库重建。

    公开题库：haonan-li/cmmlu 的 test 部分，67 个学科约 1.1 万题。
    下载走 HF_ENDPOINT 镜像（默认 hf-mirror.com），存到 <out>/cmmlu_source/。
    已有子集且题数够就直接复用，不联网。失败返回 (None, 0, 原因)，
    由调用方记 null + warning，不让基线自检因网络问题整步失败。
    """
    subset = os.path.join(out, CMMLU_SUBSET)
    if os.path.exists(subset):
        with open(subset, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        if len(rows) >= n:
            print(f"  CMMLU 复用已有子集：{len(rows)} 题（需要 {n}）", flush=True)
            return subset, n, f"复用已有子集 {len(rows)} 题"
        print(f"  CMMLU 已有子集只有 {len(rows)} 题，少于 {n}，重新备题", flush=True)

    endpoint = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
    url = f"{endpoint}/datasets/{CMMLU_REPO}/resolve/main/{CMMLU_ARCHIVE}"
    src_dir = os.path.join(out, "cmmlu_source")
    zip_path = os.path.join(src_dir, CMMLU_ARCHIVE)
    try:
        os.makedirs(src_dir, exist_ok=True)
        if not os.path.exists(zip_path):
            print(f"  CMMLU 本地无题库，从镜像下载：{url}", flush=True)
            request = urllib.request.Request(url, headers={"User-Agent": "self-data-close/novel"})
            with urllib.request.urlopen(request, timeout=60) as resp, open(zip_path, "wb") as f:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                last_report = 0
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if total and done - last_report >= max(total // 10, 1 << 20):
                        last_report = done
                        print(f"  CMMLU 下载 {done * 100 / total:.0f}% ({done // 1024}/{total // 1024} KB)", flush=True)
            print(f"  CMMLU 下载完成：{done // 1024} KB", flush=True)

        with zipfile.ZipFile(zip_path) as z:
            names = [x for x in z.namelist() if x.startswith("test/") and x.endswith(".csv")]
            print(f"  CMMLU 题库解压：{len(names)} 个学科", flush=True)
            all_rows = []
            for name in names:
                with z.open(name) as fh:
                    text = fh.read().decode("utf-8-sig", errors="replace")
                for row in csv.DictReader(text.splitlines()):
                    q = (row.get("Question") or "").strip()
                    ans = (row.get("Answer") or "").strip().upper()
                    opts = {k: (row.get(k) or "").strip() for k in "ABCD"}
                    if q and ans in opts and all(opts.values()):
                        all_rows.append({"question": q, **opts, "answer": ans})
        if len(all_rows) < n:
            return None, 0, f"公开题库只有 {len(all_rows)} 题，少于 {n}"

        # 独立种子，避免改变探针章节的打乱顺序
        pick_rng = random.Random(E.DATA_SEED * 100 + 999)
        picked = pick_rng.sample(all_rows, n)
        with open(subset, "w", encoding="utf-8") as f:
            for r in picked:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"  CMMLU 备题完成：从 {len(all_rows)} 题抽 {n} 题 → {subset}", flush=True)
        return subset, n, f"新下载题库并抽 {n} 题"
    except Exception as e:  # noqa: BLE001
        return None, 0, f"CMMLU 题库下载或解析失败：{type(e).__name__}: {e}"


def score_cmmlu(model, tok, rows, device):
    """四选一：取 A/B/C/D 里概率最高的一个，与答案比对。"""
    import torch
    hit = 0
    for qi, r in enumerate(rows, 1):
        if qi % 50 == 0 or qi == len(rows):
            print(f"  CMMLU 打分 {qi}/{len(rows)}", flush=True)
        if all(k in r for k in ("A", "B", "C", "D")):
            prompt = f"{r['question']}\nA. {r['A']}\nB. {r['B']}\nC. {r['C']}\nD. {r['D']}\n答案："
            ids = tok.encode(prompt, add_special_tokens=False)
            best, bestp = None, -1e9
            with torch.no_grad():
                logits = model(torch.tensor([ids], device=device)).logits[0, -1]
                for opt in ("A", "B", "C", "D"):
                    tid = tok.encode(opt, add_special_tokens=False)[0]
                    p = float(logits[tid])
                    if p > bestp:
                        best, bestp = opt, p
            hit += int(best == str(r["answer"]).strip().upper())
        else:
            # 无选项的填空题：用包含判分（与知识探针同口径）
            ans = str(r["answer"])
            out = ask_probe(model, tok, "", r["question"], device)
            hit += int(__import__("re").sub(r"[^\w]", "", ans) in __import__("re").sub(r"[^\w]", "", out))
    return hit / max(1, len(rows))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="基座路径或 Hugging Face 名称；不传时读 NOVEL_BASE")
    ap.add_argument("--books-csv", required=True)
    ap.add_argument("--probe-n", type=int, default=50, help="每本书的探针题数（20~200）")
    ap.add_argument("--cmmlu-n", type=int, default=500, help="CMMLU 抽样题数；题库由脚本自动备好，无需手动传文件")
    ap.add_argument("--probe-model", default=None, help="api:模型名 或 mock；不给则用 NOVEL_API_MODEL_PROBE")
    ap.add_argument("--smoke", action="store_true", help="用 SMOKE_MODEL，CMMLU 写 null")
    ap.add_argument("--no-model", action="store_true", help="不加载模型，只校验流程与探针格式")
    ap.add_argument("--ctx", type=int, default=E.CTX)
    ap.add_argument("--out", default=E.STEP["00_baseline"])
    a = ap.parse_args()
    # 平台日志按行收集：行缓冲 + 每次 print 显式 flush，保证进度实时可见
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except AttributeError:  # noqa: BLE001
        pass
    print("n0 参数：" + json.dumps(vars(a), ensure_ascii=False), flush=True)
    started = time.time()
    if a.model:
        E.BASE_MODEL = a.model
    os.makedirs(a.out, exist_ok=True)
    rng = E.rng_for(0)
    warnings = []

    # ---- 分词器 ----
    tokenizer = E.get_tokenizer()
    base = os.path.dirname(os.path.abspath(a.books_csv))
    books = list(__import__("csv").DictReader(open(a.books_csv, encoding="utf-8-sig")))
    if not books:
        raise E.Exit2(f"{a.books_csv} 里没有书")

    # ---- 读原书（复用 n1 的解析与清洗，n0 在 n1 之前跑）----
    s2t = None
    try:
        from opencc import OpenCC
        s2t = OpenCC("t2s")
    except ImportError:
        warnings.append("OpenCC 未安装，n0 统计字数时不做繁简转换（n1 会做）")
    parsed = []
    print(f"[1/5] 读取并清洗 {len(books)} 本书…", flush=True)
    for bi, b in enumerate(books, 1):
        path = os.path.join(base, b["file"])
        if not os.path.exists(path):
            raise E.Exit2(f"文件不存在：{path}")
        chapters, enc = I.read_book(path, b.get("chapter_re") or None, b.get("epub_part") or None)
        cleaned, _ = I.clean_book(b["book_id"], chapters, s2t)
        parsed.append({"book_id": b["book_id"], "title": b["title"], "group": b["group"], "encoding": enc,
                       "chapters": cleaned})
        print(f"  [{bi}/{len(books)}] {b['book_id']}：{len(chapters)} 章 → 清洗后 {len(cleaned)} 章（{enc}）", flush=True)

    # ---- 字/token 比：在全部书的前若干章上实测 ----
    sample_texts = []
    for p in parsed:
        sample_texts.extend([c["text"][:2000] for c in p["chapters"][:FRAGMENT_CHAPTERS]])
    total_chars = sum(len(t) for t in sample_texts)
    total_tokens = sum(E.n_tokens(t) for t in sample_texts)
    chars_per_token = round(total_chars / max(1, total_tokens), 4)

    # ---- 设备与模型 ----
    device, torch_mod = detect_device()
    env = {"torch": getattr(torch_mod, "__version__", None), "transformers": None, "device": device,
           "flash_attn": False, "bitsandbytes": False, "lake": lake_reachable(), "qwen3_loads": None}
    try:
        import transformers
        env["transformers"] = transformers.__version__
    except Exception:  # noqa: BLE001
        warnings.append("transformers 未安装")
    try:
        import flash_attn  # noqa: F401
        env["flash_attn"] = True
    except Exception:  # noqa: BLE001
        pass
    try:
        import bitsandbytes  # noqa: F401
        env["bitsandbytes"] = True
    except Exception:  # noqa: BLE001
        pass

    model_name = a.model or (E.SMOKE_MODEL if a.smoke else E.BASE_MODEL)
    print(f"[2/5] {'跳过基座（--no-model）' if a.no_model else f'加载基座 {model_name} → {device}…'}", flush=True)
    model = tok = None
    if a.no_model:
        warnings.append("--no-model：未加载基座，困惑度、探针答对率、CMMLU 都记 null")
    else:
        model, tok, err = load_model(model_name, a.smoke)
        if model is not None:
            model.to(device)
        env["qwen3_loads"] = model is not None
        if model is None:
            warnings.append(err)
        print(f"  基座加载 {'成功' if model is not None else '失败：' + str(err)}", flush=True)

    # ---- 探针 ----
    probe_model = a.probe_model or E.cfg("NOVEL_API_MODEL_PROBE", "")
    if probe_model == "mock":
        probe_llm = LLM(os.path.join(a.out, "cache"), backend="mock", mock_fn=mock_probe_fn())
        probe_llm.model = "mock"
        warnings.append("探针由 mock 生成：只校验格式，不代表真实探针质量")
    elif probe_model.startswith("api:"):
        probe_llm = LLM(os.path.join(a.out, "cache"), backend="api")
        probe_llm.model = probe_model[len("api:"):]
    else:
        probe_llm = None
        warnings.append("未给 --probe-model 且未配 NOVEL_API_MODEL_PROBE：本次不生成探针")

    probes, book_rows = [], []
    per_book_chapters = max(1, a.probe_n // QUESTIONS_PER_CHAPTER)
    print(f"[3/5] 困惑度 + 探针：{len(parsed)} 本书，每本最多 {per_book_chapters} 章 × {QUESTIONS_PER_CHAPTER} 题", flush=True)
    for bi, p in enumerate(parsed, 1):
        bid = p["book_id"]
        full_text = "\n\n".join(c["text"] for c in p["chapters"])
        n_chars = len(full_text)
        est_tokens = int(n_chars / max(1e-9, chars_per_token))
        row = {"book_id": bid, "n_chars": n_chars, "est_tokens": est_tokens, "base_ppl": None, "probe_acc": None}
        if model is not None:
            frag = "\n\n".join(c["text"] for c in p["chapters"][:FRAGMENT_CHAPTERS])
            print(f"  [{bi}/{len(parsed)}] {bid} 算困惑度（{len(frag)} 字）…", flush=True)
            row["base_ppl"] = ppl_of(model, tok, frag, a.ctx, device)
            print(f"  [{bi}/{len(parsed)}] {bid} 困惑度={row['base_ppl']}", flush=True)
        if probe_llm is not None:
            idxs = list(range(len(p["chapters"])))
            rng.shuffle(idxs)
            targets = idxs[:per_book_chapters]
            made, hit = 0, 0
            print(f"  [{bi}/{len(parsed)}] {bid} 开始出题：{len(targets)} 章，模型 {probe_llm.model}", flush=True)
            for qno, ci in enumerate(targets, 1):
                ch = p["chapters"][ci]
                print(f"    [{bi}/{len(parsed)}] {bid} 第 {qno}/{len(targets)} 章 → 调 API 出题…", flush=True)
                obj = probe_llm.call_json("p9", probe_llm.model, {"chapter_text": ch["text"]}) or {}
                good = validate_probes(obj.get("items", []), ch["text"])
                print(f"    [{bi}/{len(parsed)}] {bid} 第 {qno}/{len(targets)} 章 → 合格 {len(good)} 题，基座作答…", flush=True)
                for g in good:
                    pid = f"{bid}-p{len(probes):05d}"
                    probes.append({"probe_id": pid, "book_id": bid, "chapter_idx": ci + 1, **g})
                    made += 1
                    if model is not None:
                        out = ask_probe(model, tok, p["title"], g["question"], device)
                        norm = lambda s: __import__("re").sub(r"[^\w]", "", s or "")
                        hit += int(norm(g["answer"]) in norm(out))
            if model is not None and made:
                row["probe_acc"] = round(hit / made, 4)
            if made < a.probe_n:
                warnings.append(f"{bid}: 只生成 {made}/{a.probe_n} 道合格探针（原题被程序校验丢弃）")
        book_rows.append(row)

    with open(os.path.join(a.out, "probes.jsonl"), "w", encoding="utf-8") as f:
        for r in probes:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # ---- CMMLU：题库由脚本按 --cmmlu-n 自动备好 ----
    print("[4/5] CMMLU 通用能力基线…", flush=True)
    general = {"cmmlu_n": None if a.smoke else a.cmmlu_n, "cmmlu_acc": None}
    if a.smoke:
        general["cmmlu_n"] = None
    elif model is None:
        warnings.append("未加载模型：CMMLU 无法打分，记 null")
    else:
        subset, got, note = ensure_cmmlu_subset(a.out, a.cmmlu_n)
        if not subset:
            warnings.append(note + "：通用能力基线记 null")
        else:
            rows = load_cmmlu(subset, got, rng)
            general["cmmlu_n"] = len(rows)
            print(f"  CMMLU 开始打分：{len(rows)} 题", flush=True)
            general["cmmlu_acc"] = round(score_cmmlu(model, tok, rows, device), 4)
            print(f"  CMMLU 完成：答对率 {general['cmmlu_acc']}", flush=True)

    baseline = {"tokenizer": {"name": tokenizer.name, "chars_per_token": chars_per_token},
                "books": book_rows, "general": general, "env": env,
                "probe_model": probe_model or None, "smoke": bool(a.smoke), "model": None if a.no_model else model_name}
    with open(os.path.join(a.out, "baseline.json"), "w", encoding="utf-8") as f:
        json.dump(baseline, f, ensure_ascii=False, indent=1)

    ok = env["qwen3_loads"] is not False
    n_ppl = sum(1 for b in book_rows if b.get("base_ppl") is not None)
    sum_est = sum(int(b.get("est_tokens") or 0) for b in book_rows)
    probe_vals = [b.get("probe_acc") for b in book_rows if b.get("probe_acc") is not None]
    probe_txt = (f"{len(probes)} 条，平均答对率 {sum(probe_vals) / len(probe_vals):.1%}" if probe_vals
                 else f"{len(probes)} 条，答对率未测（本次未加载模型）")
    cmmlu = general["cmmlu_acc"]
    no_model_note = ("" if not a.no_model else
                     "本次以 --no-model 运行：只有分词器与环境是真值，困惑度、探针、CMMLU 全是 null，"
                     "不能当成「基座没问题」的证据；要让后面的提升可归因，这一张必须带模型重跑一次。")
    E.write_review(a.out, "n0 环境自检与基座基线",
                   {"分词器": tokenizer.name, "字/token": chars_per_token, "设备": device,
                    "Qwen3 可加载": env["qwen3_loads"], "湖仓": env["lake"],
                    "书数": len(book_rows), "探针数": len(probes),
                    "CMMLU": general["cmmlu_acc"]},
                   [f"{b['book_id']} ppl={b['base_ppl']} probe_acc={b['probe_acc']} est_tokens={b['est_tokens']}" for b in book_rows],
                   warnings,
                   extra_md=E.card_md(
                       "还没动数据，就要先回答两件事：这台机器跑不跑得动、这批书值不值得训。"
                       "不实测字/token 比，后面所有 token 预算只能靠猜；不测基座对每本书的困惑度和探针答对率，"
                       "就可能挑了一本它早就背过的书——CPT 做完看不出任何提升，还以为是方法不行。",
                       "四件事各测一遍：① 用本书正文实测分词器字/token 比（不查文档）；② 逐本算基座困惑度 base_ppl；"
                       "③ 用 P9 提示词生成知识探针并统计答对率 probe_acc；④ 抽 CMMLU 子集算通用能力基线。"
                       "同时做环境自检：Qwen3 能否加载、湖仓是否连通、设备是 mps 还是 cuda。",
                       "把「能不能做」和「值不值得做」变成数字，并给后面每一张卡片一个可比的零点："
                       "CPT 的 val_novel_loss、SFT 的字段准确率、最终评测，都要拿这一版基线做参照。",
                       [("字/token 比", "未测，只能按经验估", f"实测 {chars_per_token}"),
                        ("7 本书的 token 预算", "未知", f"合计约 {sum_est:,} token"),
                        ("基座对每本书的困惑度", "未测",
                         f"{n_ppl}/{len(book_rows)} 本有值" if n_ppl else "全部 null（本次未加载模型）"),
                        ("知识探针", "没有探针文件", probe_txt),
                        ("通用能力 CMMLU", "无基线", "null（本次未打分）" if cmmlu is None else f"{cmmlu:.1%}"),
                        ("Qwen3 能否加载", "未知",
                         "未测（--no-model）" if env["qwen3_loads"] is None else ("能" if env["qwen3_loads"] else "不能"))],
                       no_model_note))
    E.write_summary(a.out, "n0_check", ok, started, vars(a),
                    [{"path": a.books_csv, "sha256": E.sha256_file(a.books_csv)}],
                    [{"path": os.path.join(a.out, "baseline.json"), "sha256": E.sha256_file(os.path.join(a.out, "baseline.json"))},
                     {"path": os.path.join(a.out, "probes.jsonl"), "sha256": E.sha256_file(os.path.join(a.out, "probes.jsonl"))}],
                    {"books": len(book_rows), "probes": len(probes)}, warnings)
    print(f"[5/5] 写出基线文件 → {a.out}", flush=True)
    print(f"n0 完成：分词器 {tokenizer.name}，字/token {chars_per_token}，设备 {device}，"
          f"Qwen3 可加载={env['qwen3_loads']}，探针 {len(probes)} 条，CMMLU={general['cmmlu_acc']}", flush=True)
    if not ok:
        raise E.Gate(f"基座 {model_name} 加载失败：{warnings[-1] if warnings else ''}。这是整个项目的第一个风险，先解决再往下走。")


if __name__ == "__main__":
    try:
        main()
    except NotConfigured as e:
        raise E.Exit2(str(e))
