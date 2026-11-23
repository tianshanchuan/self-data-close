#!/usr/bin/env node
// 把图表定义渲染成独立 SVG 文件（流水线总报告打包用）：node render_charts.js <specs.json> <out_dir>
// specs.json = [{ file: "xx.svg", spec: {...} }]；CSS 变量替换成平台纸面配色，离线打开也能正确显示
const fs = require("fs");
const path = require("path");
const CHARTS = require(path.join(__dirname, "..", "web", "charts.js"));
const VARS = {
  "--chart-1": "#2f5d8a", "--chart-2": "#b23a1c", "--chart-3": "#2e6b43", "--chart-4": "#8a5b00", "--chart-5": "#6d5f4d",
  "--ink": "#221b12", "--ink-soft": "#3a2f22", "--muted": "#6d5f4d", "--line": "#d8cfbc", "--line-strong": "#bfb29a",
  "--surface": "#fbf7ee", "--paper": "#f3ede0", "--ok": "#2e6b43", "--warn": "#8a5b00", "--err": "#a92a1c", "--signal": "#b23a1c",
  "--font-mono": "Menlo, Consolas, monospace", "--font-sans": "PingFang SC, Microsoft YaHei, sans-serif",
};
const [specFile, outDir] = process.argv.slice(2);
const list = JSON.parse(fs.readFileSync(specFile, "utf8"));
fs.mkdirSync(outDir, { recursive: true });
let n = 0;
for (const it of list) {
  try {
    let svg = CHARTS.renderSVG(it.spec, "zh").replace(/var\((--[\w-]+)\)/g, (m, v) => VARS[v] || m);
    svg = svg.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" style="background:#fbf7ee" ').replace('height="auto"', "");
    fs.writeFileSync(path.join(outDir, it.file), svg);
    n += 1;
  } catch (e) {
    console.error(`图表 ${it.file} 渲染失败：${e.message}`);
  }
}
console.log(`渲染 ${n}/${list.length} 张图表`);
