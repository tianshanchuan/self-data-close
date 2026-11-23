"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { orderWithSupersede, summarize, pageRuns } = require("../lib/pipeline.js");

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

test("review#3：分页游标不重叠、能翻到底", () => {
  const list = Array.from({ length: 12 }, (_, i) => ({ runId: `r${i}` })); // 正序：r0 最旧
  const seen = [];
  let before = null;
  for (let k = 0; k < 10; k++) {
    const pg = pageRuns(list, 5, before);
    seen.push(...pg.page.map((x) => x.runId));
    if (!pg.nextBefore) break;
    before = pg.nextBefore;
  }
  assert.deepEqual(seen, list.map((x) => x.runId).reverse()); // 最新在前、无重叠、无遗漏
});
test("最后一页 nextBefore 为空", () => {
  const pg = pageRuns([{ runId: "a" }, { runId: "b" }], 5, null);
  assert.equal(pg.nextBefore, null);
  assert.equal(pg.hasMore, false);
});
