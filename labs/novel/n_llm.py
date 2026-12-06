"""大模型调用层：API 后端（OpenAI 兼容接口）+ 测试用 mock 后端 + 磁盘缓存。

- API：需要环境变量 NOVEL_API_BASE、NOVEL_API_KEY、NOVEL_API_MODEL_A/B/J_TRAIN/J_EVAL 等。未配置则抛 NotConfigured，
  不会静默跳过，也不会发起任何请求。
- mock：只用于测试，读标准答案 facts，不代表模型效果。
- 缓存：out/<步骤>/cache/<sha256>.json，键 = 模型名 + 提示词版本 + 完整输入。同一输入命中缓存则不再调用。
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

import n_env as E
from prompts import PROMPT_VERSION, render


class NotConfigured(RuntimeError):
    pass


def _cache_path(cache_dir, model, kind, values):
    key = E.sha256_json({"model": model, "kind": kind, "prompt_version": PROMPT_VERSION, "values": values})
    return os.path.join(cache_dir, key + ".json")


def _api_call(model, prompt, temperature, retries=4):
    base = E.cfg("NOVEL_API_BASE") or E.cfg("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    key = E.cfg("NOVEL_API_KEY") or E.cfg("DEEPSEEK_API_KEY")
    if not base or not key:
        raise NotConfigured("未配置 NOVEL_API_BASE / NOVEL_API_KEY（也可使用 DEEPSEEK_BASE_URL / DEEPSEEK_API_KEY）。API 模型名、密钥和预算需要用户提供，本模块不会自行调用。")
    payload = {"model": model, "temperature": temperature,
               "messages": [{"role": "user", "content": prompt}]}
    # GLM-5.2 支持关闭思考；glm-5.3-flash 强制思考，传 disabled/low 会 400（code 1210），必须留空不带该字段。
    thinking = E.cfg("NOVEL_THINKING_TYPE", "disabled")
    if thinking:
        payload["thinking"] = {"type": thinking}
    body = json.dumps(payload).encode("utf-8")
    # 账本抽取要跑上万次调用，偶发超时/限流不能让整个作业崩掉：网络错误和 429/5xx 退避重试。
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=body,
                                     headers={"Authorization": "Bearer " + key,
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "ignore")[:300]
            # 400/401/403 是配置或余额问题，重试没有意义，直接抛出可读原因。
            if e.code in (400, 401, 403) or attempt == retries - 1:
                raise RuntimeError(f"API {e.code}: {detail}")
            last = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt == retries - 1:
                raise
            last = e
        time.sleep(2 ** attempt)
    raise RuntimeError(f"API 调用重试 {retries} 次仍失败：{last}")


def parse_json(text):
    """容错解析（规格页第一节）：原样 loads；失败则取第一个 { 到最后一个 } 再试。"""
    try:
        return json.loads(text)
    except Exception:
        pass
    i, j = text.find("{"), text.rfind("}")
    if i != -1 and j > i:
        try:
            return json.loads(text[i:j + 1])
        except Exception:
            return None
    return None


class LLM:
    """kind 是提示词编号（p1..p10 等）。values 是模板变量字典。mock 后端用 mock_fn(kind, values) 直接给结果。"""

    def __init__(self, cache_dir, backend="api", mock_fn=None, max_calls=None):
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self.backend = backend
        self.mock_fn = mock_fn
        self.max_calls = max_calls
        self.calls = 0
        self.cache_hits = 0
        self.parse_failed = 0

    def call_json(self, kind, model, values, temperature=0.0, retries=3):
        """返回解析后的 dict；失败返回 None（计入 parse_failed，由调用方决定是否超过 2% 退出）。"""
        if self.backend == "mock":
            return self.mock_fn(kind, values)
        cpath = _cache_path(self.cache_dir, model, kind, values)
        if os.path.exists(cpath):
            self.cache_hits += 1
            with open(cpath, encoding="utf-8") as f:
                return json.load(f)
        prompt = render(kind, values)
        for attempt in range(retries):
            if self.max_calls is not None and self.calls >= self.max_calls:
                raise RuntimeError(f"已达到 --max-api-calls={self.max_calls}，停止")
            text = _api_call(model, prompt if attempt == 0 else prompt + "\n上次的输出不是合法 JSON，请只输出 JSON。", temperature)
            self.calls += 1
            obj = parse_json(text)
            if obj is not None:
                with open(cpath, "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False)
                return obj
        self.parse_failed += 1
        return None
