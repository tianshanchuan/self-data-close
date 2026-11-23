"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { validateCustomCase, canToggle, casesByInstance, TEMPLATE } = require("../lib/dbtcases.js");

test("模板本身能通过校验", () => assert.equal(validateCustomCase("custom_demo", TEMPLATE, []).ok, true));
test("名字必须 custom_ 前缀、不能重名", () => {
  assert.match(validateCustomCase("assert_x", TEMPLATE, []).errors.join(), /custom_/);
  assert.match(validateCustomCase("custom_a1", TEMPLATE, ["custom_a1"]).errors.join(), /已存在/);
  assert.match(validateCustomCase("Bad-Name", TEMPLATE, []).errors.join(), /小写字母/);
});
for (const [label, sql] of [
  ["DROP", "select 1 from {{ source('a','b') }}; drop table x"],
  ["DELETE", "delete from {{ source('a','b') }}"],
  ["INSERT 藏在 CTE 后", "with t as (select 1) insert into x select * from {{ source('a','b') }}"],
  ["多语句", "select * from {{ source('a','b') }}; select 1"],
  ["run_query 宏", "{% do run_query('drop table x') %} select * from {{ source('a','b') }}"],
  ["写死表名", "select * from iceberg.raw.dataset_manifest"],
]) {
  test(`拒绝：${label}`, () => assert.equal(validateCustomCase("custom_bad", sql, []).ok, false));
}
test("注释里的关键字不误判", () => {
  assert.equal(validateCustomCase("custom_ok", "-- 这条不 delete 任何东西\nselect * from {{ source('a','b') }} where 1=0", []).ok, true);
});
test("内置用例禁止停用；停用要原因；启用不要原因", () => {
  assert.equal(canToggle({ origin: "builtin" }, false, "临时关掉看看").ok, false);
  assert.equal(canToggle({ origin: "custom" }, false, "").ok, false);
  assert.equal(canToggle({ origin: "custom" }, false, "规则阈值待定，先停用").ok, true);
  assert.equal(canToggle({ origin: "custom" }, true, "").ok, true);
});
test("按实例聚合：一条用例在三个门禁节点 + 单独执行各一条，新的在前", () => {
  const rep = (mode, st, at) => ({ mode, scope: { mode: "version", node: "dataset.coco", version: 9 }, suiteVersion: "s1", cases: [{ id: "c1", status: st, failures: st === "fail" ? 3 : 0, version: "v1" }] });
  const m = casesByInstance([
    { runId: "a", jobId: "quality.dbt", nodeName: "dbt-dataset", startedAt: "2026-11-23T10:00", report: rep("gate", "pass") },
    { runId: "b", jobId: "quality.dbt", nodeName: "dbt-ext", startedAt: "2026-11-23T10:20", report: rep("gate", "pass") },
    { runId: "c", jobId: "quality.dbt-case", startedAt: "2026-11-23T10:30", report: rep("single", "fail") },
  ]);
  assert.deepEqual(m.c1.map((x) => [x.node, x.status]), [["单独执行", "fail"], ["dbt-ext", "pass"], ["dbt-dataset", "pass"]]);
  assert.equal(m.c1[0].failures, 3);
  assert.equal(m.c1[0].scope, "dataset.coco v9");
});
