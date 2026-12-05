"""n5 追加断言：反例——引文不在本段的事实被丢弃、B 边值不同的事实标 uncertain、
P3 合并只在置信度 ≥0.8 且依据句成立时生效（验收页 n5 行）。"""
import n_common as C
import n5_ledger as N5


def test_dropped_no_evidence_counterexample():
    stats = {"dropped_no_evidence": 0, "dropped_bad_field": 0}
    seg = "他走到山门，抬头看了看。"
    bad = [{"entity": "甲", "field": "位置", "value": "渡口", "evidence_quote": "他走到渡口"}]
    assert N5.validate(bad, N5.norm(seg), stats) == [], "引文不在本段里必须丢弃"
    assert stats["dropped_no_evidence"] == 1

    good = [{"entity": "甲", "field": "位置", "value": "山门", "evidence_quote": "他走到山门"}]
    assert len(N5.validate(good, N5.norm(seg), stats)) == 1
    assert stats["dropped_no_evidence"] == 1, "合规引文不应增加丢弃计数"

    too_long = [{"entity": "甲", "field": "位置", "value": "山门", "evidence_quote": "山" * 41}]
    N5.validate(too_long, N5.norm(seg), stats)
    assert stats["dropped_no_evidence"] == 2, "引文超过 40 字也算不合规"


def test_b_side_different_value_is_uncertain():
    seg = "他走到山门。"
    fa = [{"entity": "甲", "field": "位置", "value": "山门", "item": None, "item_status": None,
           "other_entity": None, "evidence_quote": "他走到山门"}]
    fb = [{**fa[0], "value": "渡口"}]
    stats = {"single_side": 0}
    out = N5.merge_two(fa, fb, seg, stats)
    assert len(out) == 2 and stats["single_side"] == 2
    assert all((not f["agree"]) and f["uncertain"] for f in out), "值不同不能算 agree"
    rows = [{"entity": f["entity"], "field": f["field"], "value": f["value"], "item": None, "item_status": None,
             "other_entity": None, "agree": f["agree"], "uncertain": f["uncertain"], "unresolved": False,
             "valid_from_seg": 0, "valid_to_seg": None} for f in out]
    assert C.state_at(rows, 0) == {}, "uncertain 的事实不能进入状态表"

    # 对照：同值且引文相距不超过 60 字才算 agree
    fb_ok = [{**fa[0], "evidence_quote": "山门"}]
    ok = N5.merge_two(fa, fb_ok, seg, {"single_side": 0})
    assert len(ok) == 1 and ok[0]["agree"] and not ok[0]["uncertain"]


def test_p3_merge_requires_confidence_and_quote():
    text = "三哥即张三，二人都认得。"
    entities = {"张三": N5.new_entity("b01", "张三")}
    meta = {"张三": {"chapter": 1, "quote": "张三"}}
    alias_map, ledger, events, accepted = {}, [], [], []
    stats = {"aliases_merged": 0, "unresolved_entities": 0}

    # 置信度不足：不合并，标 unresolved
    N5.apply_merges("b01", [{"from": "三哥", "into": "张三", "confidence": 0.5, "basis_quote": "三哥即张三"}],
                    text, entities, meta, alias_map, ledger, events, accepted, stats)
    assert alias_map == {} and "三哥" in entities
    assert entities["三哥"]["unresolved_mentions"], "低置信度的名字必须记进 unresolved_mentions"
    assert stats["unresolved_entities"] == 1

    # 依据句不在原文：同样不合并
    N5.apply_merges("b01", [{"from": "三哥", "into": "张三", "confidence": 0.95, "basis_quote": "书中从未写过这句"}],
                    text, entities, meta, alias_map, ledger, events, accepted, stats)
    assert alias_map == {}

    # 置信度够且依据句在原文：合并生效，已有行改挂到规范名
    ledger.append({"entity_id": "三哥", "other_entity_id": None})
    events.append({"entity_id": "三哥"})
    accepted.append({"entity": "三哥", "field": "位置", "value": "山门"})
    N5.apply_merges("b01", [{"from": "三哥", "into": "张三", "confidence": 0.9, "basis_quote": "三哥即张三"}],
                    text, entities, meta, alias_map, ledger, events, accepted, stats)
    assert alias_map["三哥"] == "张三"
    assert "三哥" in entities["张三"]["aliases"]
    assert "三哥" not in entities
    assert ledger[0]["entity_id"] == "张三" and events[0]["entity_id"] == "张三"
    assert accepted[0]["entity"] == "张三"
    assert stats["aliases_merged"] == 1
