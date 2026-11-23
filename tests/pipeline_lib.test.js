"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { orderWithSupersede, summarize } = require("../lib/pipeline.js");

test("同实例多版本：最新为准，旧版本标取代", () => {
  const out = orderWithSupersede([{ version: 1, instance: 7 }, { version: 2, instance: 8 }, { version: 4, instance: 7 }]);
  assert.deepEqual(out.map((x) => [x.version, x.supersededBy || null]), [[4, null], [2, null], [1, 4]]);
  assert.equal(out[0].regenerated, 1);
});
test("摘要：门禁无结论保持 null，不变成「不通过」", () => {
  const s = summarize({ version: 3, id: "a", runId: "r" }, { instance: { id: 9 }, key: { gate_passed: null }, counts: {}, warnings: [], self_checks: [] });
  assert.equal(s.gatePassed, null);
  assert.equal(s.instance, 9);
});
