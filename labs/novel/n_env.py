"""小说数据闭环（项目C）公共配置。写法对齐 labs/pretrain/p_env.py。

环境变量（全部可选）：
  NOVEL_OUT            输出根目录，默认 labs/novel/out
  NOVEL_TOKENIZER      qwen（默认，加载 BASE_MODEL）| char（测试用字符级分词器）
  NOVEL_BASE           正式基座，默认 Qwen/Qwen3-8B-Base
  NOVEL_SMOKE_BASE     冒烟基座，默认 Qwen/Qwen3-0.6B-Base
  NOVEL_DATA_SEED      数据顺序、抽样（默认 42）
  NOVEL_MODEL_SEED     初始化、LoRA、dropout（默认 0）
  NOVEL_CTX            CPT 窗口长度（默认 4096）
"""
import hashlib
import json
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# 湖仓读写复用 labs/surround/lab_env（接口规格第一节：唯一允许 import 的其他实验模块）。
# 湖仓栈没起时不让它挡住本地步骤：所有湖仓函数都先过 lake_ready()。
sys.path.insert(0, os.path.join(HERE, "..", "surround"))
try:
    import lab_env as _L
except Exception:            # pragma: no cover - 没装依赖时也要能跑本地步骤
    _L = None


def cfg(key, default=""):
    return os.environ.get(key, default)


OUT = cfg("NOVEL_OUT", os.path.join(HERE, "out"))
STEP = {k: os.path.join(OUT, k) for k in (
    "00_replay", "00_baseline", "01_raw", "02_holdout", "03_dedup", "04_filtered", "05_ledger",
    "06_cpt_mix", "07_sft_build", "08_gate", "09_cpt", "10_sft", "11_dpo", "12_eval")}

RUNTIME = cfg("NOVEL_RUNTIME", "auto")          # auto | torch-cuda | torch-rocm（mlx 未实现）
REPLAY_RATIO = float(cfg("NOVEL_REPLAY", "0.2"))
TOKEN_DTYPE = "uint32"                           # Qwen3 词表约 15 万，超过 uint16 上限 65535

def _local_or_repo(env_key, default_repo, local_dirs):
    """环境变量优先；没设时，本地已下载好的目录优先于 HF 仓库名。

    本机访问 huggingface.co 会超时（要走 hf-mirror），而 transformers 只认仓库名就会去连网。
    本地有完整副本（config.json 存在）就直接用本地路径，离线也能跑。
    """
    v = os.environ.get(env_key)
    if v:
        return v
    for d in local_dirs:
        d = os.path.expanduser(d)
        if os.path.isfile(os.path.join(d, "config.json")):
            return d
    return default_repo


BASE_MODEL = _local_or_repo("NOVEL_BASE", cfg("NOVEL_MODEL", "Qwen/Qwen3-8B-Base"), ["~/models/Qwen3-8B-Base", "~/models/Qwen3-0.6B-Base"])
SMOKE_MODEL = _local_or_repo("NOVEL_SMOKE_BASE", "Qwen/Qwen3-0.6B-Base", ["~/models/Qwen3-0.6B-Base"])
TOKENIZER = cfg("NOVEL_TOKENIZER", "qwen")
CTX = int(cfg("NOVEL_CTX", "4096"))
DATA_SEED = int(cfg("NOVEL_DATA_SEED", "42"))
MODEL_SEED = int(cfg("NOVEL_MODEL_SEED", "0"))
CHAR_OFFSET = 70000          # 字符级测试分词器：ID = 码点 + 70000，故意超过 uint16
CHAR_VOCAB = 135600


def ensure_dirs(names=None):
    for k, d in STEP.items():
        if names is None or k in names:
            os.makedirs(d, exist_ok=True)


def rng_for(step_no, extra=0):
    """各步骤的抽样随机数：DATA_SEED*100 + 步骤号 + extra。"""
    return random.Random(DATA_SEED * 100 + step_no + extra)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_json(obj):
    return sha256_bytes(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def require_file(path, label):
    """Require a materialized upstream artifact and report a readable input error."""
    if not path or not os.path.isfile(path):
        raise Exit2(f"{label}不存在：{path}")
    return path


def verify_upstream_summary(artifact_path, expected_step, strict=False):
    """Check that an artifact is the output of the immediately preceding card.

    Standalone tests intentionally use small hand-built inputs, so lineage is
    optional by default. Platform cards pass --strict-lineage and refuse to
    consume an artifact whose summary is missing, stale, or marked failed.
    """
    artifact_path = require_file(artifact_path, "上游产物")
    step_dir = os.path.dirname(artifact_path)
    summary_path = os.path.join(step_dir, "summary.json")
    if not os.path.isfile(summary_path):
        if strict:
            raise Exit2(f"上游 {expected_step} 缺少 summary.json：{summary_path}")
        return None
    try:
        summary = json.load(open(summary_path, encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise Exit2(f"上游 {expected_step} 的 summary.json 无法读取：{e}")
    if summary.get("step") != expected_step:
        raise Exit2(f"上游摘要步骤不匹配：期望 {expected_step}，实际 {summary.get('step')}")
    if summary.get("ok") is not True:
        raise Exit2(f"上游 {expected_step} 未成功，不能继续：{summary_path}")
    actual = sha256_file(artifact_path)
    records = summary.get("outputs") or []
    record = next((x for x in records if x.get("path") == artifact_path), None)
    if record is None and len(records) == 1:
        record = records[0]
    expected = record.get("sha256") if record else None
    if expected and expected != actual:
        raise Exit2(f"上游 {expected_step} 产物已变化：{artifact_path}（摘要 {expected[:12]}…，实际 {actual[:12]}…）")
    if strict and not expected:
        raise Exit2(f"上游 {expected_step} 未记录产物指纹：{summary_path}")
    return summary


def require_columns(df, columns, label):
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise Exit2(f"{label}缺少字段：{', '.join(missing)}")


class CharTokenizer:
    name = "char-test"
    vocab_size = CHAR_VOCAB
    eos_id = 1                    # 测试用 EOS：比字符 ID 小，不会与正文冲突
    eos_token_id = 1              # 与 HF 分词器同名，生成时直接传 pad_token_id

    def encode(self, text, **_):
        return [ord(c) + CHAR_OFFSET for c in text]

    def decode(self, ids):
        # 随机初始化的小模型会生成任意 ID，可能落到代理区（0xD800~0xDFFF）或超出 Unicode，
        # 直接 chr() 会产生无法写进 parquet 的孤立代理字符，这里一律跳过。
        out = []
        for i in ids:
            cp = int(i) - CHAR_OFFSET
            if cp < 0 or cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
                continue
            out.append(chr(cp))
        return "".join(out)


_TOK = None


def get_tokenizer():
    """返回带 encode(text)->list[int] 的分词器。qwen 模式会加载 BASE_MODEL 的分词器。"""
    global _TOK
    if _TOK is None:
        if TOKENIZER == "char":
            _TOK = CharTokenizer()
        else:
            from transformers import AutoTokenizer
            t = AutoTokenizer.from_pretrained(BASE_MODEL)

            class _Wrap:
                name = BASE_MODEL
                vocab_size = t.vocab_size
                eos_id = t.eos_token_id

                def encode(self, text):
                    return t.encode(text, add_special_tokens=False)

                def decode(self, ids):
                    return t.decode([int(i) for i in ids], skip_special_tokens=True)

            _TOK = _Wrap()
    return _TOK


def n_tokens(text):
    return len(get_tokenizer().encode(text))


def write_summary(step_dir, step, ok, started, params, inputs, outputs, counts, warnings):
    """每步统一产出 summary.json（规格页第二节）。"""
    doc = {"step": step, "ok": bool(ok), "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
           "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "params": params, "inputs": inputs,
           "outputs": outputs, "counts": counts, "warnings": warnings}
    os.makedirs(step_dir, exist_ok=True)
    with open(os.path.join(step_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return doc


def card_md(problem, strategy, goal, before, note=None):
    """「这张卡片做了什么」：问题 / 策略 / 目标 + 动手前后的状态对比。

    before 是 [(维度, 动手前, 动手后), ...]。三段文字是稳定的（讲这张卡的设计），
    对比表是数据驱动的（讲这一版数据的实际变化），两者分开写，重跑时只有数字会变。
    """
    lines = ["## 这张卡片做了什么", "",
             f"**解决什么问题**：{problem}", "",
             f"**用了什么策略**：{strategy}", "",
             f"**达成什么目标**：{goal}", "",
             "| 维度 | 动手前 | 动手后 |", "| --- | --- | --- |"]
    for name, b, a in before:
        lines.append(f"| {name} | {b} | {a} |")
    if note:
        lines += ["", note]
    return lines


def write_review(step_dir, title, rows, samples=None, warnings=None, extra_md=None):
    """review.md 不超过一页：关键数字表 + 可选附加段落 + 随机 5 条样例 + 全部 warnings（规格页第二节）。"""
    os.makedirs(step_dir, exist_ok=True)
    lines = [f"# {title}", "", "| 项 | 值 |", "| --- | --- |"]
    for k, v in rows.items():
        lines.append(f"| {k} | {v} |")
    if extra_md:
        lines += [""] + list(extra_md)
    if samples:
        lines += ["", "## 样例", ""]
        for s in samples[:5]:
            lines.append("```")
            lines.append(str(s)[:1200])
            lines.append("```")
    if warnings:
        lines += ["", "## warnings", ""]
        lines += [f"- {w}" for w in warnings]
    with open(os.path.join(step_dir, "review.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ---------- 湖仓（可选） ----------
def lake_ready():
    """湖仓是否可用：lab_env 能 import 且 Trino 能连上。不可用时所有湖仓函数都不该被调用。"""
    if _L is None:
        return False
    try:
        _L.trino("SELECT 1")
        return True
    except Exception:
        return False


def to_iceberg_many(items):
    """items = [(DataFrame, "schema.table", 分区列列表或 None), ...]，一次 spark-sql 写多张表。"""
    if _L is None:
        raise RuntimeError("labs/surround/lab_env 不可用，无法写 Iceberg")
    return _L.to_iceberg_many(items)


def trino_df(sql):
    if _L is None:
        raise RuntimeError("labs/surround/lab_env 不可用，无法查询 Trino")
    return _L.trino_df(sql)


class Exit2(SystemExit):
    """参数或输入错误（退出码 2）。"""

    def __init__(self, msg):
        import sys
        print("错误：" + msg, file=sys.stderr)
        super().__init__(2)
        self.msg = msg


class Gate(SystemExit):
    """门禁失败（退出码 1），下游不能继续。"""

    def __init__(self, msg):
        import sys
        print("门禁失败：" + msg, file=sys.stderr)
        super().__init__(1)
        self.msg = msg
