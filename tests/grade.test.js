// 生产级认证单元测试：node --test tests/
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { productionGrade } = require("../lib/grade.js");

const clean = { available: true, dirty: false, commit: "abc" };
function world(runs, grades) {
  const byId = new Map(runs.map((r) => [r.runId, r]));
  return {
    runById: (id) => byId.get(id) || null,
    gradeOf: (r) => (grades[r.runId] ? { level: grades[r.runId] } : null),
    effectiveInputs: (list) => (list || []).filter((i) => i.source !== "unused"),
  };
}
const R = (runId, jobId, inst, inputs = [], code = clean) => ({ runId, jobId, orch: inst ? { instance: String(inst) } : null, inputs, code, status: "success" });

test("编排实例 + 同实例上游 + 干净代码 + 可信 → 生产级", () => {
  const up = R("u1", "train.yolo-ft", 11);
  const run = R("r1", "eval.coco-map", 11, [{ key: "weights", runId: "u1", role: "weights" }]);
  const g = productionGrade(run, {}, "trusted", world([up, run], { u1: "production" }));
  assert.equal(g.level, "production");
  assert.deepEqual(g.reasons, []);
});

test("单卡手动运行 → 探索级", () => {
  const g = productionGrade(R("r1", "eval.coco-map", null), {}, "trusted", world([], {}));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons[0], /不在编排实例/);
});

test("上游来自其它实例 → 探索级", () => {
  const up = R("u1", "train.yolo-ft", 9);
  const run = R("r1", "eval.coco-map", 11, [{ key: "weights", runId: "u1", role: "weights" }]);
  const g = productionGrade(run, {}, "trusted", world([up, run], { u1: "production" }));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons.join(), /不是实例 #11 产出的/);
});

test("Bug A：冠军基线跨实例但是生产级发布 → 不降级", () => {
  const champ = R("c1", "release.promote", 8);
  const w = R("u1", "train.yolo-ft", 11);
  const run = R("r1", "eval.coco-map", 11, [{ key: "weights", runId: "u1", role: "weights" }, { key: "champion", runId: "c1", role: "baseline" }]);
  const g = productionGrade(run, {}, "trusted", world([champ, w, run], { c1: "production", u1: "production" }));
  assert.equal(g.level, "production");
});

test("Bug A 反例：冠军基线是探索级 → 探索级", () => {
  const champ = R("c1", "release.promote", null);
  const run = R("r1", "eval.coco-map", 11, [{ key: "champion", runId: "c1", role: "baseline" }]);
  const g = productionGrade(run, {}, "trusted", world([champ, run], { c1: "exploratory" }));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons.join(), /基线 release\.promote/);
});

test("Bug B：同实例上游是探索级 → 等级向下游传递", () => {
  const ev = R("e1", "eval.coco-map", 11);
  const gate = R("g1", "eval.regression", 11, [{ key: "metrics", runId: "e1", role: "eval" }]);
  const g = productionGrade(gate, {}, "trusted", world([ev, gate], { e1: "exploratory" }));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons.join(), /探索级结论/);
});

test("role=prev 的累积输入来自旧实例 → 不算外部输入", () => {
  const prev = R("p1", "loop.rounds", 7);
  const gate = R("g1", "eval.regression", 11);
  const run = R("r1", "loop.rounds", 11, [{ key: "gate", runId: "g1", role: "gate" }, { key: "prev", runId: "p1", role: "prev" }]);
  const g = productionGrade(run, {}, "trusted", world([prev, gate, run], { g1: "production", p1: "exploratory" }));
  assert.equal(g.level, "production");
});

test("代码有未提交改动 / 没有代码记录 → 探索级", () => {
  assert.match(productionGrade(R("r1", "x", 11, [], { available: true, dirty: true }), {}, "trusted", world([], {})).reasons.join(), /未提交/);
  assert.match(productionGrade(R("r1", "x", 11, [], null), {}, "trusted", world([], {})).reasons.join(), /没有代码版本/);
});

test("可信度不是「可信」/ 没有专属规则 → 探索级", () => {
  assert.match(productionGrade(R("r1", "x", 11), {}, "partial", world([], {})).reasons.join(), /部分可信/);
  assert.match(productionGrade(R("r1", "x", 11), { generic: true }, "trusted", world([], {})).reasons.join(), /专属结论规则/);
});

test("非流水线作业的输入不参与实例检查（如外部原始数据）", () => {
  const src = R("s1", "data.coco", null);
  const run = R("r1", "lakehouse.ingest", 11, [{ key: "dataset", runId: "s1", role: "dataset" }]);
  assert.equal(productionGrade(run, {}, "trusted", world([src, run], {})).level, "production");
});

test("review#2：上游等级缺失（gradeOf=null）→ 探索级，不能放行", () => {
  const up = R("u1", "train.yolo-ft", 11);
  const run = R("r1", "eval.coco-map", 11, [{ key: "weights", node: "train.yolo-ft", runId: "u1", role: "weights" }]);
  const g = productionGrade(run, {}, "trusted", world([up, run], {}));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons.join(), /没有可核验的等级/);
});

test("review#2：流水线输入的运行记录不存在 → 探索级", () => {
  const run = R("r1", "eval.coco-map", 11, [{ key: "weights", node: "train.yolo-ft", runId: "gone", role: "weights" }]);
  const g = productionGrade(run, {}, "trusted", world([run], {}));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons.join(), /不存在/);
});

test("基线必须来自 release.promote", () => {
  const fake = R("t1", "train.yolo-ft", 3);
  const run = R("r1", "eval.coco-map", 11, [{ key: "champion", node: "train.yolo-ft", runId: "t1", role: "baseline" }]);
  const g = productionGrade(run, {}, "trusted", world([fake, run], { t1: "production" }));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons.join(), /不是发布产出的冠军/);
});

test("闭环第二轮：同实例第一轮训练权重作为基线（baseline-instance）→ 生产级", () => {
  const w1 = R("t1", "train.yolo-ft", 11);
  const w2 = R("t2", "train.yolo-ft", 11);
  const run = R("r1", "eval.coco-map", 11, [{ key: "weights", runId: "t2", role: "weights" }, { key: "baseweight", runId: "t1", role: "baseline-instance" }]);
  const g = productionGrade(run, {}, "trusted", world([w1, w2, run], { t1: "production", t2: "production" }));
  assert.equal(g.level, "production");
});

test("baseline-instance 来自其它实例 → 探索级", () => {
  const w1 = R("t1", "train.yolo-ft", 9);
  const run = R("r1", "eval.coco-map", 11, [{ key: "baseweight", runId: "t1", role: "baseline-instance" }]);
  const g = productionGrade(run, {}, "trusted", world([w1, run], { t1: "production" }));
  assert.equal(g.level, "exploratory");
  assert.match(g.reasons.join(), /不是本实例/);
});
