#!/usr/bin/env python3
"""小说项目 n0~n12 的顺序编排器（本地单机，一次跑一步）。

依赖关系按工作台方案「编排（无环）」一节：

    n0 → n1 → n2 → n3 → n4 ─┬→ n5 → n7 ─┐
                            └→ n6 ──────┴→ n8 (门禁)
    n8 → n9 (r1)          → n10 init=cpt (b2) → n11 (b3)
    n8 → n10 init=base (b1)
    n8 → n10 --b0 (b0) ───────────────────────────────→ n12

只支持 mock 模式：测试书（spec/make_fixture.py 生成）、mock 抽取器、mock 动作/陷阱模型、
--tiny 随机小模型。不调用任何真实 API，不下载模型，不碰 out/ 下的真实产物。

用法：
    <venv>/bin/python labs/novel/run_pipeline.py --mode mock [--work /tmp/novel_dryrun]

退出码：0 全部跑完；1 某一步门禁或脚本失败，之后的步骤全部跳过；2 编排器自身参数错误。
每步的 stdout/stderr 写入 <work>/logs/<步骤>.log，汇总写入 <work>/pipeline_report.json。
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable


def run_step(name, script, args, env, log_dir):
    """运行一个脚本，返回 (退出码, 耗时秒)。输出全部落到日志文件。"""
    t0 = time.time()
    cmd = [PY, os.path.join(HERE, script)] + args
    p = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, env=env)
    with open(os.path.join(log_dir, f"{name}.log"), "w", encoding="utf-8") as f:
        f.write("$ " + " ".join(cmd) + "\n\n--- stdout ---\n" + p.stdout + "\n--- stderr ---\n" + p.stderr)
    return p.returncode, time.time() - t0


def build_steps(w, fx):
    """返回步骤列表。w 是工作目录（输出根），fx 是测试书目录。

    每一项：(步骤名, 脚本, 参数列表, 上游步骤列表, 是否为门禁)
    参数全部显式给出，不依赖脚本里的默认路径。
    """
    books = os.path.join(fx, "books.csv")
    O = lambda *p: os.path.join(w, *p)  # noqa: E731
    chap01 = O("01_raw", "chapters.parquet")
    chap03 = O("03_dedup", "chapters.parquet")
    chap04 = O("04_filtered", "chapters.parquet")
    manifest = O("02_holdout", "split_manifest.json")
    replay = os.path.join(fx, "replay", "replay.txt")
    expected = os.path.join(fx, "expected")
    return [
        ("n0", "n0_check.py", ["--books-csv", books, "--probe-n", "6", "--probe-model", "mock",
                               "--no-model", "--out", O("00_baseline")], [], False),
        ("n1", "n1_ingest.py", ["--books-csv", books, "--out", O("01_raw")], ["n0"], False),
        ("n2", "n2_holdout.py", ["--chapters", chap01, "--books-csv", books, "--val-blocks", "1",
                                 "--block-chapters", "1", "--buffer", "1", "--strict-lineage", "--out", O("02_holdout")], ["n1"], False),
        ("n3", "n3_dedup.py", ["--chapters", chap01, "--manifest", manifest, "--books-csv", books,
                               "--ngram", "5", "--num-perm", "128", "--sim", "0.8", "--book-sim", "0.5",
                               "--strict-lineage", "--out", O("03_dedup")], ["n2"], False),
        ("n4", "n4_filter.py", ["--chapters", chap03, "--min-cjk", "0.6", "--min-chars", "50",
                                "--strict-lineage", "--out", O("04_filtered")], ["n3"], False),
        ("n5", "n5_ledger.py", ["--chapters", chap04, "--manifest", manifest,
                                "--extractor-a", f"mock:{expected}", "--extractor-b", f"mock:{expected}",
                                "--seg-max-tokens", "120", "--seg-soft-tokens", "60", "--seg-min-tokens", "20",
                                "--out", O("05_ledger")], ["n4"], False),
        ("n6", "n6_cpt_mix.py", ["--chapters", chap04, "--manifest", manifest, "--recipe", "series",
                                 "--replay-file", replay, "--replay-ratio", "0.2", "--ctx", "64",
                                 "--epochs", "3", "--out", O("06_cpt_mix", "series")], ["n4"], False),
        ("n7", "n7_sft_build.py", ["--ledger-dir", O("05_ledger"), "--chapters", chap04, "--manifest", manifest,
                                   "--n-samples", "600", "--window-tokens", "400", "--near-max", "100",
                                   "--mid-max", "250", "--trap-per-cell", "1", "--action-model", "mock",
                                   "--trap-model", "mock", "--out", O("07_sft_build")], ["n5"], False),
        ("n8", "n8_gate.py", ["--sft-dir", O("07_sft_build"), "--cpt-dir", O("06_cpt_mix", "series"),
                              "--manifest", manifest, "--ledger-dir", O("05_ledger"), "--chapters", chap04,
                              "--ngram", "24", "--overlap-max", "0.5", "--trap-per-cell", "1", "--ctx", "64",
                              "--allow-thin-cells", "--out", O("08_gate")], ["n6", "n7"], True),
        ("n9", "n9_cpt_train.py", ["--mix-dir", O("06_cpt_mix", "series"), "--tiny", "--max-steps", "30",
                                   "--run-name", "r1", "--global-batch-seqs", "4", "--eval-frac", "0.3",
                                   "--out", O("09_cpt")], ["n8"], False),
        ("n10-b0", "n10_sft.py", ["--b0", "--data-dir", O("07_sft_build"), "--tiny", "--run-name", "b0",
                                  "--max-len", "256", "--limit-eval", "4", "--final", "--out", O("10_sft")], ["n8"], False),
        ("n10-b1", "n10_sft.py", ["--init", "base", "--data-dir", O("07_sft_build"), "--tiny", "--run-name", "b1",
                                  "--max-train-steps", "10", "--epochs", "1", "--max-len", "256", "--accum", "2",
                                  "--limit-eval", "4", "--final", "--out", O("10_sft")], ["n8"], False),
        ("n10-b2", "n10_sft.py", ["--init", "cpt", "--cpt-dir", O("09_cpt"), "--cpt-run", "r1",
                                  "--data-dir", O("07_sft_build"), "--tiny", "--run-name", "b2",
                                  "--max-train-steps", "10", "--epochs", "1", "--max-len", "256", "--accum", "2",
                                  "--limit-eval", "4", "--final", "--out", O("10_sft")], ["n9"], False),
        ("n11", "n11_dpo.py", ["--sft-run", "b2", "--sft-dir", O("10_sft"), "--data-dir", O("07_sft_build"),
                               "--k", "4", "--max-prompts", "40", "--max-steps", "5", "--limit-eval", "4",
                               "--judge", "mock", "--final", "--run-name", "b3", "--out", O("11_dpo")], ["n10-b2"], False),
        ("n12", "n12_compare.py", ["--runs", f"B0={O('10_sft', 'b0')},B1={O('10_sft', 'b1')},"
                                             f"B2={O('10_sft', 'b2')},B3={O('11_dpo', 'b3')}",
                                   "--bootstrap", "200", "--seed", "0", "--trap-per-cell", "1",
                                   "--out", O("12_eval")], ["n10-b0", "n10-b1", "n11"], False),
    ]


def make_fixture(w):
    """生成确定性的测试书（同 seed 同输出）。"""
    fx = os.path.join(w, "fixtures")
    p = subprocess.run([PY, os.path.join(HERE, "spec", "make_fixture.py"), "--out", fx,
                        "--seed", "7", "--chapters", "12"], capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"生成测试书失败：{p.stderr[-800:]}")
    return fx


def write_mock_audit(w):
    """n8 的 G5 要求人工抽查结果。mock 模式下没有人，这里写一个带 mock 标记的占位文件。

    这是 dry-run 专用：文件里 mock=true，真实书必须人工填写，不能用这个文件过门禁。
    """
    d = os.path.join(w, "05_ledger")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "audit_result.json"), "w", encoding="utf-8") as f:
        json.dump({"mock": True, "checked": 100, "total_facts": 282, "correct_facts": 282,
                   "precision": 1.0, "note": "dry-run 占位，真实书必须人工抽查后填写"}, f, ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser(description="小说项目 n0~n12 顺序编排（mock dry-run）")
    ap.add_argument("--mode", choices=["mock"], default="mock", help="目前只支持 mock")
    ap.add_argument("--work", default="/tmp/novel_dryrun", help="输出根目录，默认 /tmp/novel_dryrun，不碰 labs/novel/out")
    ap.add_argument("--only", default=None, help="逗号分隔的步骤名，只跑这些步骤及其上游（调试用）")
    a = ap.parse_args()

    w = os.path.abspath(a.work)
    if os.path.abspath(w) == os.path.abspath(os.path.join(HERE, "out")):
        print("错误：不允许把 dry-run 输出写到 labs/novel/out（那里是真实产物）", file=sys.stderr)
        return 2
    os.makedirs(os.path.join(w, "logs"), exist_ok=True)

    env = dict(os.environ, NOVEL_TOKENIZER="char", NOVEL_OUT=w)
    fx = make_fixture(w)
    steps = build_steps(w, fx)
    names = [s[0] for s in steps]
    deps = {s[0]: s[3] for s in steps}

    targets = set(names)
    if a.only:
        want = [x.strip() for x in a.only.split(",") if x.strip()]
        bad = [x for x in want if x not in names]
        if bad:
            print(f"错误：未知步骤 {bad}，可选 {names}", file=sys.stderr)
            return 2
        targets = set()
        stack = list(want)
        while stack:
            x = stack.pop()
            if x not in targets:
                targets.add(x)
                stack.extend(deps[x])

    results = {}
    failed = None
    total0 = time.time()
    for name, script, args, ups, gate in steps:
        if name not in targets:
            continue
        if failed:
            results[name] = {"status": "skipped", "reason": f"上游 {failed} 失败"}
            continue
        if name == "n8":
            write_mock_audit(w)  # G5 的 mock 占位，见 write_mock_audit 的注释
        code, sec = run_step(name, script, args, env, os.path.join(w, "logs"))
        status = {0: "ok", 1: "gate_fail", 2: "input_error"}.get(code, f"exit_{code}")
        results[name] = {"status": status, "exit_code": code, "seconds": round(sec, 1), "script": script}
        print(f"{name:8s} {script:20s} {status:12s} {sec:6.1f}s", flush=True)
        if code != 0:
            failed = name
            results[name]["log"] = os.path.join(w, "logs", f"{name}.log")

    report = {"mode": a.mode, "work": w, "total_seconds": round(time.time() - total0, 1),
              "failed_at": failed, "steps": results}
    with open(os.path.join(w, "pipeline_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(f"\n总耗时 {report['total_seconds']}s；报告：{os.path.join(w, 'pipeline_report.json')}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
