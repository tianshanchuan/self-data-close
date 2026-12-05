"""n8 门禁：干净输入全通过；三个反例各自退出码 1 且对应门禁 ok=false（验收页 n8 行）。"""
import json
import os
import shutil

import numpy as np
import pandas as pd

from conftest import load_jsonl, run


def gate_cmd(pipe, sft_dir, cpt_dir, extra=None):
    return ["n8_gate.py", "--sft-dir", sft_dir, "--cpt-dir", cpt_dir,
            "--manifest", os.path.join(pipe["step"]("02_holdout"), "split_manifest.json"),
            "--ledger-dir", pipe["step"]("05_ledger"),
            "--chapters", os.path.join(pipe["step"]("04_filtered"), "chapters.parquet"),
            "--ngram", "24", "--overlap-max", "0.5", "--trap-per-cell", "1"] + (extra or [])


def gate_of(report, gid):
    return next(g for g in report["gates"] if g["id"] == gid)


def test_clean_input_passes(pipe):
    p = run(gate_cmd(pipe, pipe["step"]("07_sft_build"), os.path.join(pipe["step"]("06_cpt_mix"), "series"),
                     ["--allow-thin-cells"]), env=pipe["env"])
    rep = json.load(open(os.path.join(pipe["step"]("08_gate"), "gate_report.json"), encoding="utf-8"))
    assert rep["ok"] is True, json.dumps(rep, ensure_ascii=False)[:1500]
    assert all(g["ok"] for g in rep["gates"])
    # 题量不足的格子必须如实列出来（测试书数据少，允许空格；但不能悄悄放过）
    thin = gate_of(rep, "G6")["detail"]["thin"]
    assert all(t["n"] < 1 for t in thin)
    # 回归：mock 的 P6 若带「动作含事实词就判泄漏」的启发式，「持有」格子会被全部误杀
    assert not [t for t in thin if t["type"] == "持有"], "持有格子的陷阱题不应被 mock 误杀"


def test_g1_blocks_leaked_chapter(pipe, tmp_path):
    """把 c01 的一章写进 train_e0.bin：G1 必须失败。"""
    cpt = tmp_path / "cpt"
    shutil.copytree(os.path.join(pipe["step"]("06_cpt_mix"), "series"), cpt)
    ch = pd.read_parquet(os.path.join(pipe["step"]("04_filtered"), "chapters.parquet"))
    held = ch[(ch.book_id == "c01") & (ch.chapter_idx == 3)].text.iloc[0]
    ids = [ord(c) + 70000 for c in held][:64]
    p = cpt / "train_e0.bin"
    arr = np.fromfile(p, dtype=np.uint32)
    arr[:64] = np.array(ids, dtype=np.uint32)
    arr.tofile(p)
    # 文件改了，G7 也会失败；重算 manifest 里的 sha256 才能单独验证 G1
    man = json.load(open(cpt / "manifest.json", encoding="utf-8"))
    import hashlib
    for f in man["files"]:
        f["sha256"] = hashlib.sha256((cpt / f["name"]).read_bytes()).hexdigest()
    json.dump(man, open(cpt / "manifest.json", "w", encoding="utf-8"), ensure_ascii=False)
    run(gate_cmd(pipe, pipe["step"]("07_sft_build"), str(cpt), ["--allow-thin-cells"]), expect=1, env=pipe["env"])
    rep = json.load(open(os.path.join(pipe["step"]("08_gate"), "gate_report.json"), encoding="utf-8"))
    assert gate_of(rep, "G1")["ok"] is False


def test_g2_blocks_future_evidence(pipe, tmp_path):
    """把某条样本的 max_evidence_seg_in_prompt 改成不小于 seg_idx：G2 必须失败。"""
    sft = tmp_path / "sft"
    shutil.copytree(os.path.join(pipe["step"]("07_sft_build")), sft)
    rows = load_jsonl(str(sft / "train.jsonl"))
    for r in rows:
        if r.get("kind") in ("change", "noop") and r["seg_idx"] > 0:
            r["meta"]["max_evidence_seg_in_prompt"] = r["seg_idx"]
            break
    with open(sft / "train.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    run(gate_cmd(pipe, str(sft), os.path.join(pipe["step"]("06_cpt_mix"), "series"), ["--allow-thin-cells"]),
        expect=1, env=pipe["env"])
    rep = json.load(open(os.path.join(pipe["step"]("08_gate"), "gate_report.json"), encoding="utf-8"))
    assert gate_of(rep, "G2")["ok"] is False


def test_g4_blocks_dev_sample_in_train(pipe, tmp_path):
    """把 b03（B_dev）的一条样本放进 train.jsonl：G4 必须失败。"""
    sft = tmp_path / "sft"
    shutil.copytree(os.path.join(pipe["step"]("07_sft_build")), sft)
    dev = load_jsonl(str(sft / "dev.jsonl"))[0]
    with open(sft / "train.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(dev, ensure_ascii=False) + "\n")
    run(gate_cmd(pipe, str(sft), os.path.join(pipe["step"]("06_cpt_mix"), "series"), ["--allow-thin-cells"]),
        expect=1, env=pipe["env"])
    rep = json.load(open(os.path.join(pipe["step"]("08_gate"), "gate_report.json"), encoding="utf-8"))
    assert gate_of(rep, "G4")["ok"] is False


def test_g5_blocks_missing_audit(pipe, tmp_path):
    """没有 audit_result.json（人工抽查没做）时 G5 必须失败。"""
    led = tmp_path / "ledger"
    shutil.copytree(os.path.join(pipe["step"]("05_ledger")), led)
    (led / "audit_result.json").unlink()
    cmd = gate_cmd(pipe, pipe["step"]("07_sft_build"), os.path.join(pipe["step"]("06_cpt_mix"), "series"),
                   ["--allow-thin-cells"])
    cmd[cmd.index("--ledger-dir") + 1] = str(led)
    run(cmd, expect=1, env=pipe["env"])
    rep = json.load(open(os.path.join(pipe["step"]("08_gate"), "gate_report.json"), encoding="utf-8"))
    assert gate_of(rep, "G5")["ok"] is False
