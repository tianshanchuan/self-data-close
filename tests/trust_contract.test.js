// 可信度审计契约测试：确认 12 项检查都在、等级规则不变（静态解析 server.js，不启动服务）
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const src = fs.readFileSync(path.join(__dirname, "..", "server.js"), "utf8");
const body = src.slice(src.indexOf("function trustAudit("), src.indexOf("// 生产级认证见 lib/grade.js"));

const CHECKS = ["pinned", "code", "quality", "leakage", "dsver", "method", "files", "snapshot", "lake", "reconcile", "rule", "bypass"];
for (const id of CHECKS) {
  test(`可信度检查「${id}」存在`, () => assert.match(body, new RegExp(`add\\("${id}"`)));
}
test("任一 fail → 不可作结论；任一 warn → 部分可信；否则可信", () => {
  assert.match(body, /some\(\(x\) => x\.status === "fail"\) \? "untrusted" : checks\.some\(\(x\) => x\.status === "warn"\) \? "partial" : "trusted"/);
});
test("没有结论规则 / 运行未成功 → 无数据结论（不进入 12 项）", () => {
  assert.match(body, /return \{ level: "none"/);
});
test("可信度结果里必须带生产级认证", () => {
  assert.match(body, /grade: productionGrade\(run, c, level\)/);
});
test("发布要求门禁与其依据的评测都是生产级", () => {
  assert.match(src, /要求评测与门禁都是生产级/);
});
test("演示数据链路判失败、方法缺陷判警告", () => {
  assert.match(body, /add\("method", "方法与数据真实性", "fail"/);
  assert.match(body, /add\("method", "方法与数据真实性", "warn"/);
});
