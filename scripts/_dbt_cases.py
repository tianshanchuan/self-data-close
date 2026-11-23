"""dbt 用例目录（门禁 / 单条执行 / 控制台共用）：枚举用例、计算用例版本、停用清单、结果解析。

用例 = dbt 的一个 test 节点：
- singular：dbt/tests/*.sql（内置）与 dbt/tests/custom/*.sql（用户新增）；
- generic：sources.yml 里的列级断言（not_null / unique / accepted_values），名字由 dbt 生成。
用例版本 = 该用例定义内容的 sha1 前 12 位（singular=SQL 文件；generic=它在 sources.yml 里的那段定义），
用例集版本 = 全部用例版本排序后再取 sha1——门禁报告记下它，事后能对上「当时跑的是哪一套断言」。
"""
import hashlib
import json
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
DBT = os.path.join(ROOT, "dbt")
STATE = os.path.join(DBT, "case_state.json")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


def sha(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def load_state():
    try:
        with open(STATE, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    d.setdefault("disabled", {})
    return d


def singular_cases():
    out = []
    for sub, origin in (("tests", "builtin"), (os.path.join("tests", "custom"), "custom")):
        d = os.path.join(DBT, sub)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.endswith(".sql"):
                continue
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                src = fh.read()
            name = f[:-4]
            tables = re.findall(r"source\(\s*'(\w+)'\s*,\s*'(\w+)'\s*\)", src)
            out.append({"id": name, "name": name, "kind": "singular", "origin": origin, "path": os.path.relpath(os.path.join(d, f), ROOT),
                        "targets": [f"{a}.{b}" for a, b in tables], "scoped": "version_scope(" in src,
                        "doc": "\n".join(l[2:].strip() for l in src.splitlines() if l.startswith("--"))[:500], "code": src, "version": sha(src)})
    return out


def generic_cases(manifest=None):
    """列级断言：优先从 dbt manifest（编译后有准确 unique_id）取；没有 manifest 时从 sources.yml 推导。"""
    out = []
    if manifest:
        for uid, n in manifest.get("nodes", {}).items():
            if n.get("resource_type") != "test" or n.get("test_metadata") is None:
                continue
            meta = n["test_metadata"]
            src = (n.get("sources") or [[None, None]])[0]
            col = n.get("column_name")
            body = json.dumps({"test": meta.get("name"), "kwargs": {k: v for k, v in (meta.get("kwargs") or {}).items() if k != "model"},
                               "where": (n.get("config") or {}).get("where")}, sort_keys=True, ensure_ascii=False)
            out.append({"id": n["name"], "name": n["name"], "kind": "generic", "origin": "builtin", "path": "dbt/models/sources.yml",
                        "targets": [f"{src[0]}.{src[1]}" + (f".{col}" if col else "")] if src and src[0] else [], "test": meta.get("name"),
                        # 作用域：未渲染的 where 含 var('ds_node')，渲染后含 dataset_node = …；两种都算「按版本」（全量时渲染为 1 = 1，也算配置了作用域）
                        "scoped": bool(re.search(r"ds_node|dataset_node|1 = 1", str((n.get("config") or {}).get("where") or ""))),
                        "doc": f"{meta.get('name')}（{col or ''}）", "code": body, "compiled": n.get("compiled_code"), "version": sha(body), "unique_id": uid})
    return out


# 带 dataset_node / dataset_version 列的表：只有它们才谈得上「按版本」；闭环 marts 表按业务键整表断言，作用域不适用
VERSIONED = {"iceberg_raw.dataset_manifest", "iceberg_raw.dataset_images", "iceberg_staging.dataset_split_stats", "iceberg_marts.dataset_quality"}


def all_cases(manifest=None):
    cases = singular_cases() + generic_cases(manifest)
    for c in cases:
        tabs = {".".join(t.split(".")[:2]) for t in c.get("targets") or []}
        if tabs and not (tabs & VERSIONED):
            c["scoped"] = None  # 不适用
    st = load_state()["disabled"]
    for c in cases:
        d = st.get(c["id"])
        c["enabled"] = d is None
        c["disabled"] = d
    return cases


def suite_version(cases):
    return sha("|".join(sorted(f"{c['id']}:{c['version']}" for c in cases if c.get("enabled", True))))


def exclude_args(cases):
    """停用清单 → dbt --exclude（只有用户新增的用例允许停用；内置用例出现在清单里视为非法，忽略并报告）。"""
    ex, illegal = [], []
    for c in cases:
        if c.get("enabled", True):
            continue
        if c["origin"] != "custom":
            illegal.append(c["id"])
            continue
        ex.append(c["id"])
    return ex, illegal


def parse_results(run_results, manifest=None, max_rows=0):
    """run_results.json → 每条用例的结果：status pass/fail/warn/error/skip、失败行数、耗时、编译 SQL。"""
    nodes = (manifest or {}).get("nodes", {})
    out = []
    for r in (run_results or {}).get("results", []):
        uid = r.get("unique_id", "")
        if not uid.startswith("test."):
            continue
        n = nodes.get(uid, {})
        name = n.get("name") or uid.split(".")[-1]
        out.append({"id": name, "unique_id": uid, "status": r.get("status"), "failures": r.get("failures"),
                    "message": (r.get("message") or "")[:300], "elapsed_s": round(r.get("execution_time") or 0, 3),
                    "compiled": (r.get("compiled_code") or n.get("compiled_code") or "")[:4000]})
    return out
