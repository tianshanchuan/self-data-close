#!/usr/bin/env node
// 复刻规格文档站生成器：把 docs/spec/*.md 编译为单文件 HTML（左侧目录树 + 页内锚点 + 全文搜索 + 跨章跳转）。
// 用法：node docs/spec/tools/build_site.mjs
// 产出：docs/spec/index.html
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const specDir = resolve(here, "..");

// ── 章节清单（顺序即阅读顺序）──────────────────────────────────
const MANIFEST = [
  { key: "00", file: "00-总则与验收定义.md", group: "起点" },
  { key: "01", file: "01-系统全景与运行时.md", group: "系统与机制" },
  { key: "02", file: "02-数据模型与状态机.md", group: "系统与机制" },
  { key: "03", file: "03-作业目录.md", group: "系统与机制" },
  { key: "04", file: "04-运行引擎.md", group: "系统与机制" },
  { key: "05", file: "05-湖仓链路.md", group: "系统与机制" },
  { key: "06", file: "06-结论层与可信度.md", group: "系统与机制" },
  { key: "07", file: "07-API契约.md", group: "系统与机制" },
  { key: "08", file: "08-设计系统.md", group: "系统与机制" },
  { key: "09", file: "09-页面规格.md", group: "页面规格" },
  { key: "09a", file: "09a-概览与项目.md", group: "页面规格" },
  { key: "09b", file: "09b-站点与湖仓.md", group: "页面规格" },
  { key: "09c", file: "09c-观测与运行报告.md", group: "页面规格" },
  { key: "09d", file: "09d-编排与总报告.md", group: "页面规格" },
  { key: "09e", file: "09e-用例与代码.md", group: "页面规格" },
  { key: "09f", file: "09f-学习与评测.md", group: "页面规格" },
  { key: "10", file: "10-交互与状态机.md", group: "交付与验收" },
  { key: "11", file: "11-编排与流水线报告.md", group: "交付与验收" },
  { key: "12", file: "12-复刻验收手册.md", group: "交付与验收" },
];

// ── 工具 ──────────────────────────────────────────────────────
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const escAttr = (s) => esc(s).replace(/"/g, "&quot;");
const normNum = (n) => n.replace(/^0+(\d)/, "$1");

// 编号 → 锚点 id；"04.9" → "sec-4-9"，"09a.1" → "sec-9a-1"
const idOfNum = (n) => "sec-" + normNum(n).replace(/\./g, "-");

// ── Markdown 解析（子集：标题/表格/代码/列表/引用/分隔线/段落）──
function parse(md) {
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  const blocks = [];
  let i = 0;
  let h2seq = 0;
  let h3seq = 0;
  let otherSeq = 0;

  while (i < lines.length) {
    const ln = lines[i];

    // 代码块
    if (/^```/.test(ln)) {
      const lang = ln.slice(3).trim();
      const buf = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      blocks.push({ t: "code", lang, text: buf.join("\n") });
      continue;
    }

    // 标题
    let m = ln.match(/^(#{1,4})\s+(.*)$/);
    if (m) {
      const level = m[1].length;
      const raw = m[2].trim();
      const numM = raw.match(/^(\d{1,2}[a-f]?(?:\.\d+){0,3})\s+/);
      let num = null;
      let id;
      if (numM) {
        num = numM[1];
        id = idOfNum(num);
      } else if (level === 2) {
        id = `h2-${++h2seq}`;
      } else if (level === 3) {
        id = `h3-${++h3seq}`;
      } else {
        id = `hb-${++otherSeq}`;
      }
      blocks.push({ t: "h", level, num, id, text: raw });
      i++;
      continue;
    }

    // 表格
    if (/^\s*\|/.test(ln) && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1])) {
      const splitRow = (s) => {
        const cells = [];
        let cur = "";
        for (let k = 0; k < s.length; k++) {
          const ch = s[k];
          if (ch === "\\" && s[k + 1] === "|") { cur += "|"; k++; continue; }
          if (ch === "|") { cells.push(cur); cur = ""; continue; }
          cur += ch;
        }
        cells.push(cur);
        // 去掉首尾空单元（行首/行尾的竖线）
        if (cells.length && cells[0].trim() === "") cells.shift();
        if (cells.length && cells[cells.length - 1].trim() === "") cells.pop();
        return cells.map((c) => c.trim());
      };
      const head = splitRow(ln);
      const aligns = splitRow(lines[i + 1]).map((c) =>
        /^:-+:$/.test(c) ? "center" : /^-+:$/.test(c) ? "right" : "left"
      );
      i += 2;
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(splitRow(lines[i++]));
      blocks.push({ t: "table", head, aligns, rows });
      continue;
    }

    // 分隔线
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(ln)) { blocks.push({ t: "hr" }); i++; continue; }

    // 引用
    if (/^\s*>/.test(ln)) {
      const buf = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) buf.push(lines[i++].replace(/^\s*>\s?/, ""));
      blocks.push({ t: "quote", text: buf.join("\n") });
      continue;
    }

    // 列表
    if (/^\s*([-*]|\d+\.)\s+/.test(ln)) {
      const buf = [];
      while (i < lines.length && (/^\s*([-*]|\d+\.)\s+/.test(lines[i]) || /^\s{2,}\S/.test(lines[i]) && buf.length)) buf.push(lines[i++]);
      blocks.push({ t: "list", lines: buf });
      continue;
    }

    // 空行
    if (!ln.trim()) { i++; continue; }

    // 段落
    const buf = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|\s*>|\s*([-*]|\d+\.)\s+|\s*\|)/.test(lines[i])) buf.push(lines[i++]);
    if (!buf.length) { i++; continue; }
    blocks.push({ t: "p", text: buf.join("\n") });
  }
  return blocks;
}

// ── 列表树 ────────────────────────────────────────────────────
function listTree(lines) {
  const root = { children: [] };
  const stack = [{ indent: -1, node: root }];
  for (const ln of lines) {
    const m = ln.match(/^(\s*)([-*]|\d+\.)\s+(.*)$/);
    if (!m) {
      // 续行：并入上一项
      const last = stack[stack.length - 1].node;
      if (last.items && last.items.length) last.items[last.items.length - 1].text += " " + ln.trim();
      continue;
    }
    const indent = m[1].length;
    const ordered = /^\d/.test(m[2]);
    let text = m[3];
    let task = null;
    const tm = text.match(/^\[([ xX])\]\s+(.*)$/);
    if (tm) { task = tm[1].toLowerCase() === "x"; text = tm[2]; }
    while (stack.length > 1 && indent <= stack[stack.length - 1].indent) stack.pop();
    const parent = stack[stack.length - 1].node;
    let list = parent.children[parent.children.length - 1];
    if (!list || list.kind !== "list" || list.ordered !== ordered) {
      list = { kind: "list", ordered, items: [] };
      parent.children.push(list);
    }
    const item = { kind: "item", text, task, children: [] };
    list.items.push(item);
    stack.push({ indent, node: item });
  }
  return root;
}

// ── 内联渲染 ──────────────────────────────────────────────────
const XREF = new Map(); // 编号 → id（解析完标题后填充）

function renderInline(s) {
  let t = esc(s);
  const codes = [];
  // 行内代码 / 截图占位
  t = t.replace(/`([^`]+)`/g, (m, c) => {
    codes.push(c);
    return `\u0000${codes.length - 1}\u0000`;
  });
  // 粗体 / 斜体
  t = t.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  t = t.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  // 链接
  t = t.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (m, txt, href) => {
    const ext = /^https?:/.test(href);
    return `<a href="${escAttr(href)}"${ext ? ' target="_blank" rel="noopener"' : ""}>${txt}</a>`;
  });
  // 白名单内联标签还原
  t = t.replace(/&lt;(\/?)(b|strong|em|br|span|kbd)((?:\s[^&]*?)?)&gt;/g, "<$1$2$3>");
  // 跨章引用：见 04.9 → 链接
  t = t.replace(/见\s*(\d{1,2}[a-f]?(?:\.\d+){1,3})/g, (m, num) => {
    const id = XREF.get(normNum(num));
    return id ? `见 <a class="xref" href="#${id}">${num}</a>` : m;
  });
  // 还原代码 / 图片
  t = t.replace(/\u0000(\d+)\u0000/g, (m, idx) => {
    const c = codes[+idx];
    if (/^assets\/screens\/[\w.\-]+\.png$/.test(c)) {
      return `<img class="shot" src="${escAttr(c)}" alt="${escAttr(c)}">`;
    }
    return `<code>${c}</code>`;
  });
  return t;
}

function renderList(node) {
  const out = [];
  for (const ch of node.children) {
    if (ch.kind !== "list") continue;
    const tag = ch.ordered ? "ol" : "ul";
    out.push(`<${tag}>`);
    for (const it of ch.items) {
      const cls = it.task !== null ? ' class="task"' : "";
      const box = it.task !== null ? `<span class="tick${it.task ? " on" : ""}"></span>` : "";
      out.push(`<li${cls}>${box}${renderInline(it.text)}${renderList(it)}</li>`);
    }
    out.push(`</${tag}>`);
  }
  return out.join("");
}

function renderBlocks(blocks) {
  const out = [];
  for (const b of blocks) {
    if (b.t === "h") {
      const inner = renderInline(b.text);
      const hash = `<a class="hash" href="#${b.id}" aria-label="锚点">#</a>`;
      out.push(`<h${b.level} id="${b.id}" data-num="${b.num || ""}">${inner}${hash}</h${b.level}>`);
    } else if (b.t === "p") {
      out.push(`<p>${renderInline(b.text)}</p>`);
    } else if (b.t === "code") {
      out.push(
        `<div class="codewrap"><div class="codebar"><span>${esc(b.lang || "text")}</span><button class="copy" type="button">复制</button></div>` +
        `<pre class="code"><code>${esc(b.text)}</code></pre></div>`
      );
    } else if (b.t === "table") {
      const th = b.head.map((c, k) => `<th style="text-align:${b.aligns[k] || "left"}">${renderInline(c)}</th>`).join("");
      const tr = b.rows
        .map((r) => "<tr>" + b.head.map((_, k) => `<td style="text-align:${b.aligns[k] || "left"}">${renderInline(r[k] || "")}</td>`).join("") + "</tr>")
        .join("");
      out.push(`<div class="tablewrap"><table><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table></div>`);
    } else if (b.t === "quote") {
      out.push(`<blockquote>${b.text.split("\n").map((x) => renderInline(x)).join("<br>")}</blockquote>`);
    } else if (b.t === "hr") {
      out.push("<hr>");
    } else if (b.t === "list") {
      out.push(renderList(listTree(b.lines)));
    }
  }
  return out.join("\n");
}

// ── 组装 ──────────────────────────────────────────────────────
const chapters = [];
const sections = []; // 搜索索引
let totalLines = 0;

for (const m of MANIFEST) {
  const raw = readFileSync(join(specDir, m.file), "utf8");
  totalLines += raw.split("\n").length;
  const blocks = parse(raw);
  const h1 = blocks.find((b) => b.t === "h" && b.level === 1);
  const title = h1 ? h1.text.replace(/^[\d a-f]+/, "").trim() : m.file;
  const chapterId = "ch-" + m.key;
  // 未编号标题的兜底 id 加章节前缀，避免跨章重名（h3-1 在 19 章里会重复 19 次）
  for (const b of blocks) {
    if (b.t === "h" && b.id && /^h[23b]-/.test(b.id)) b.id = `${m.key}-${b.id}`;
  }
  if (h1) h1.id = `${chapterId}-title`;

  // 章节内标题 → 侧栏 + 搜索索引
  const nav = [];
  let cur = null;
  for (const b of blocks) {
    if (b.t !== "h") {
      // 正文只进搜索索引，绝不进侧栏
      if (cur) {
        const chunk = b.text || (b.head ? b.head.join(" ") + " " + b.rows.flat().join(" ") : "");
        cur.body += " " + chunk.replace(/[*`#>|]/g, " ");
      }
      continue;
    }
    if (b.num) XREF.set(normNum(b.num), b.id);
    if (b.level === 1) continue;
    const entry = {
      id: b.id, num: b.num,
      title: b.text.replace(/^[\d a-f.]+/, "").replace(/[`*]/g, "").trim(),
      level: b.level, chapter: m.key, chapterTitle: title, body: "",
    };
    sections.push(entry);
    // 侧栏只收编号小节（h2 全收；h3 仅编号的收），避免「布局骨架」这类重复项
    if (b.level === 2 || (b.level === 3 && b.num)) nav.push(entry);
    cur = entry;
  }

  chapters.push({ ...m, id: chapterId, title, nav, html: renderBlocks(blocks), lines: raw.split("\n").length });
}

// 二次渲染：跨章引用需要完整 XREF，重跑一遍替换
for (const ch of chapters) {
  ch.html = ch.html.replace(/见\s*(\d{1,2}[a-f]?(?:\.\d+){1,3})(?![\d.])/g, (m, num) => {
    const id = XREF.get(normNum(num));
    return id ? `见 <a class="xref" href="#${id}">${num}</a>` : m;
  });
}

// 侧栏
const groups = [];
for (const ch of chapters) {
  let g = groups.find((x) => x.name === ch.group);
  if (!g) { g = { name: ch.group, items: [] }; groups.push(g); }
  g.items.push(ch);
}
const navHTML = groups
  .map(
    (g) => `<div class="navgroup"><div class="navgroup-title">${esc(g.name)}</div>` +
      g.items.map(
        (ch) => `<div class="navch" data-ch="${ch.id}">
  <a class="navch-link" href="#${ch.id}"><span class="navch-k">${esc(ch.key)}</span><span class="navch-t">${esc(ch.title)}</span></a>
  <div class="navsecs">${ch.nav.map((n) => `<a class="navsec lv${n.level}" href="#${n.id}" data-sec="${n.id}" title="${escAttr(n.title)}">${esc(n.num ? n.num + " " : "")}${esc(n.title)}</a>`).join("")}</div>
</div>`
      ).join("") + `</div>`
  )
  .join("");

const contentHTML = chapters
  .map(
    (ch, i) => `<article class="chapter" id="${ch.id}" data-key="${ch.key}">
${ch.html}
<div class="chnav">
  ${i > 0 ? `<a class="btn" href="#${chapters[i - 1].id}">← ${esc(chapters[i - 1].key)} ${esc(chapters[i - 1].title)}</a>` : "<span></span>"}
  ${i < chapters.length - 1 ? `<a class="btn" href="#${chapters[i + 1].id}">${esc(chapters[i + 1].key)} ${esc(chapters[i + 1].title)} →</a>` : "<span></span>"}
</div>
</article>`
  )
  .join("\n");

const INDEX = sections.map((s) => ({ id: s.id, num: s.num, t: s.title, ch: s.chapter, ct: s.chapterTitle, lv: s.level, b: s.body.slice(0, 900) }));

const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>落地方案 · self-data-close 复刻规格</title>
<style>
:root{
  --paper:#f3ede0; --surface:#fbf7ee; --ink:#221b12; --ink-soft:#3a2f22; --muted:#6d5f4d;
  --line:#d8cfbc; --line-strong:#bfb29a; --signal:#b23a1c; --ok:#2e6b43; --warn:#8a5b00; --err:#a92a1c;
  --sans:"PingFang SC","Hiragino Sans GB","Noto Sans SC","Source Han Sans SC","Microsoft YaHei",sans-serif;
  --mono:"SF Mono","JetBrains Mono","Source Code Pro",Menlo,Consolas,monospace;
  --rail:300px;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.7 var(--sans);-webkit-font-smoothing:antialiased}
a{color:var(--signal);text-decoration:none}
a:hover{text-decoration:underline}
code{font-family:var(--mono);font-size:.9em;background:rgba(34,27,18,.06);padding:1px 5px;border-radius:3px}
/* 顶栏 */
header.top{position:sticky;top:0;z-index:40;display:flex;align-items:center;gap:16px;padding:12px 20px;background:var(--paper);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;font-weight:600}
.brand svg{display:block}
.brand small{font:400 12px var(--mono);color:var(--muted);font-weight:400}
.meta{margin-left:auto;font:12px var(--mono);color:var(--muted);white-space:nowrap}
.searchbox{position:relative;flex:0 1 420px}
.searchbox input{width:100%;height:38px;padding:0 34px 0 12px;border:1px solid var(--line-strong);border-radius:3px;background:var(--surface);font:14px var(--sans);color:var(--ink)}
.searchbox input:focus{outline:2px solid rgba(178,58,28,.25);border-color:var(--signal)}
.searchbox kbd{position:absolute;right:8px;top:9px;font:11px var(--mono);color:var(--muted);border:1px solid var(--line);border-radius:3px;padding:1px 5px;background:var(--paper)}
#results{position:absolute;top:44px;left:0;right:0;max-height:60vh;overflow:auto;background:var(--surface);border:1px solid var(--line-strong);border-radius:6px;box-shadow:-8px 8px 0 rgba(34,27,18,.08);display:none}
#results.on{display:block}
.res{padding:8px 12px;border-bottom:1px solid var(--line);cursor:pointer;font-size:13px}
.res:last-child{border-bottom:0}
.res.on,.res:hover{background:rgba(178,58,28,.08)}
.res b{font-weight:600}
.res .rch{font:11px var(--mono);color:var(--muted);display:block}
.res .snip{color:var(--muted);font-size:12px;margin-top:2px;display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.res mark{background:rgba(178,58,28,.18);color:var(--ink);padding:0 2px;border-radius:2px}
/* 布局 */
.frame{display:grid;grid-template-columns:var(--rail) minmax(0,1fr);align-items:start}
nav.rail{position:sticky;top:var(--hdr,61px);height:calc(100vh - var(--hdr,61px));overflow-y:auto;border-right:1px solid var(--line);padding:16px 12px 40px}
.navgroup{margin-bottom:14px}
.navgroup-title{font:11px var(--mono);letter-spacing:.06em;color:var(--muted);padding:6px 8px 4px}
.navch{margin:1px 0}
.navch-link{display:flex;gap:8px;align-items:baseline;padding:6px 8px;border-radius:3px;color:var(--ink);font-size:14px}
.navch-link:hover{background:rgba(34,27,18,.05);text-decoration:none}
.navch-k{font:11px var(--mono);color:var(--signal);min-width:26px}
.navsecs{display:none;margin:0 0 6px 34px;border-left:1px solid var(--line);padding-left:8px}
.navch.open .navsecs{display:block}
.navsec{display:block;padding:3px 6px;font-size:12.5px;color:var(--ink-soft);border-radius:3px;line-height:1.45}
.navsec.lv3{font-size:12px;color:var(--muted);padding-left:12px}
.navsec:hover{background:rgba(34,27,18,.05);text-decoration:none}
.navsec.on{background:rgba(178,58,28,.1);color:var(--signal);font-weight:600}
.navch.on>.navch-link{background:rgba(178,58,28,.08);color:var(--signal);font-weight:600}
/* 正文 */
main{padding:28px 40px 120px;min-width:0}
main>*{max-width:860px}
.chapter{padding-bottom:40px;margin-bottom:40px;border-bottom:1px solid var(--line)}
.chapter:last-child{border-bottom:0}
h1{font-size:30px;line-height:1.3;font-weight:600;margin:8px 0 18px}
h2{font-size:21px;line-height:1.4;font-weight:600;margin:40px 0 12px;padding-bottom:8px;border-bottom:1px solid var(--line);scroll-margin-top:calc(var(--hdr,61px) + 15px)}
h3{font-size:16.5px;font-weight:600;margin:26px 0 8px;scroll-margin-top:calc(var(--hdr,61px) + 15px)}
h4{font-size:15px;font-weight:600;margin:20px 0 6px}
p{margin:10px 0;color:var(--ink-soft)}
strong{color:var(--ink)}
.hash{opacity:0;margin-left:8px;font:400 13px var(--mono);color:var(--muted)}
h1:hover .hash,h2:hover .hash,h3:hover .hash{opacity:1}
hr{border:0;border-top:1px solid var(--line);margin:28px 0}
blockquote{margin:14px 0;padding:10px 14px;border-left:3px solid var(--signal);background:var(--surface);border-radius:0 3px 3px 0;color:var(--ink-soft);font-size:14px}
blockquote p{margin:0;font-size:14px}
ul,ol{margin:10px 0;padding-left:22px;color:var(--ink-soft)}
li{margin:5px 0}
li.task{list-style:none;margin-left:-18px}
.tick{display:inline-block;width:12px;height:12px;border:1px solid var(--line-strong);border-radius:2px;margin-right:7px;vertical-align:-1px;background:var(--surface)}
.tick.on{background:var(--ok);border-color:var(--ok)}
main p,main li,main blockquote{overflow-wrap:anywhere}
main code{overflow-wrap:anywhere}
.tablewrap{overflow-x:auto;margin:14px 0;border:1px solid var(--line);border-radius:6px;background:var(--surface)}
table{border-collapse:collapse;width:100%;font-size:13.5px}
th,td{padding:8px 12px;border-bottom:1px solid var(--line);vertical-align:top}
th{background:rgba(34,27,18,.04);font-weight:600;white-space:nowrap;font-size:13px}
tbody tr:last-child td{border-bottom:0}
tbody tr:hover{background:rgba(178,58,28,.04)}
.codewrap{margin:14px 0;border:1px solid var(--line);border-radius:6px;overflow:hidden;background:#221b12}
.codebar{display:flex;justify-content:space-between;align-items:center;padding:5px 10px;background:#1a140d;color:#a89a80;font:11px var(--mono)}
.codebar .copy{background:transparent;border:1px solid #4a3d2c;color:#c9bda6;font:11px var(--mono);border-radius:3px;padding:2px 8px;cursor:pointer}
.codebar .copy:hover{border-color:#a89a80;color:#e8dfcf}
pre.code{margin:0;padding:14px 16px;overflow-x:auto;color:#e8dfcf;font:12.5px/1.65 var(--mono);tab-size:2}
pre.code code{background:none;padding:0;color:inherit;font-size:inherit}
.xref{font-family:var(--mono);font-size:.92em;border-bottom:1px dotted var(--signal)}
.shot{display:block;max-width:100%;margin:10px 0;border:1px solid var(--line-strong);border-radius:4px;background:var(--surface)}
.chnav{display:flex;justify-content:space-between;gap:16px;margin-top:36px}
.btn{display:inline-flex;align-items:center;gap:8px;min-height:40px;padding:8px 16px;border:1px solid var(--line-strong);border-radius:3px;color:var(--ink);font-size:14px;background:transparent}
.btn:hover{background:var(--surface);text-decoration:none;border-color:var(--ink)}
.flash{animation:flash 1.4s ease}
@keyframes flash{0%{background:rgba(178,58,28,.18)}100%{background:transparent}}
/* 移动端 */
.menu{display:none;border:1px solid var(--line-strong);background:var(--surface);border-radius:3px;width:38px;height:38px;font-size:16px;cursor:pointer}
@media (max-width:1023px){
  .frame{grid-template-columns:minmax(0,1fr)}
  nav.rail{position:fixed;inset:var(--hdr,61px) auto 0 0;width:min(320px,86vw);z-index:60;background:var(--paper);transform:translateX(-102%);transition:transform .25s ease;box-shadow:8px 0 0 rgba(34,27,18,.06)}
  body.nav-open nav.rail{transform:none}
  .menu{display:inline-flex;align-items:center;justify-content:center}
  main{padding:20px 16px 80px}
  .meta{display:none}
  header.top{flex-wrap:wrap;row-gap:8px}
  .brand small{display:none}
  .searchbox{order:3;flex:1 1 100%}
  .searchbox kbd{display:none}
  .searchbox input{padding-right:12px}
  body.nav-open::after{content:"";position:fixed;inset:var(--hdr,61px) 0 0 0;background:rgba(34,27,18,.35);z-index:50}
}
@media print{
  header.top,nav.rail,.chnav,.hash,.codebar .copy{display:none!important}
  .frame{display:block}
  main{padding:0;max-width:none}
  .chapter{page-break-before:always;border:0}
  .codewrap{background:#f7f3ea}
  pre.code{color:#221b12}
}
</style>
</head>
<body>
<header class="top">
  <button class="menu" id="menu" aria-label="目录">☰</button>
  <div class="brand">
    <svg viewBox="0 0 32 32" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2"><path d="M5 9h6v5h10V9h6M5 23h6v-5h10v5h6"/></svg>
    <span>落地方案<small> · self-data-close 复刻规格</small></span>
  </div>
  <div class="searchbox">
    <input id="q" type="search" placeholder="搜索章节、标题、正文…" autocomplete="off" aria-label="搜索">
    <kbd>/</kbd>
    <div id="results" role="listbox"></div>
  </div>
  <div class="meta">${chapters.length} 章 · ${sections.length} 节 · ${totalLines} 行</div>
</header>
<div class="frame">
  <nav class="rail" aria-label="文档目录">${navHTML}</nav>
  <main id="main">
${contentHTML}
  </main>
</div>
<script>
const INDEX = ${JSON.stringify(INDEX)};
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

// ── 侧栏展开/高亮 ─────────────────────────────────────────────
const chapters = $$('.navch');
function openChapter(id) {
  chapters.forEach((c) => c.classList.toggle('open', c.dataset.ch === id));
  chapters.forEach((c) => c.classList.toggle('on', c.dataset.ch === id));
}
openChapter(location.hash ? (document.querySelector(location.hash)?.closest('.chapter')?.id || 'ch-00') : 'ch-00');

// ── 滚动定位当前节 ────────────────────────────────────────────
const heads = $$('main h1, main h2, main h3');
let ticking = false;
function spy() {
  ticking = false;
  const y = window.scrollY + 90;
  let cur = heads[0];
  for (const h of heads) { if (h.getBoundingClientRect().top <= 90) cur = h; else break; }
  if (!cur) return;
  const ch = cur.closest('.chapter');
  if (ch) openChapter(ch.id);
  $$('.navsec').forEach((a) => a.classList.toggle('on', a.dataset.sec === cur.id));
}
addEventListener('scroll', () => { if (!ticking) { ticking = true; requestAnimationFrame(spy); } }, { passive: true });
spy();

// ── 搜索 ──────────────────────────────────────────────────────
const q = $('#q'), box = $('#results');
let hits = [], hi = -1;
function snippet(text, pos, len) {
  const a = Math.max(0, pos - 24), b = Math.min(text.length, pos + len + 40);
  return (a > 0 ? '…' : '') + text.slice(a, b).replace(/\\s+/g, ' ') + (b < text.length ? '…' : '');
}
function search(term) {
  const t = term.trim().toLowerCase();
  if (!t) { box.classList.remove('on'); box.innerHTML = ''; hits = []; return; }
  hits = INDEX.map((s) => {
    const inTitle = (s.t + ' ' + (s.num || '')).toLowerCase().indexOf(t);
    const inBody = (s.b || '').toLowerCase().indexOf(t);
    if (inTitle < 0 && inBody < 0) return null;
    return { s, score: inTitle >= 0 ? 0 : 1, at: inTitle >= 0 ? inTitle : inBody };
  }).filter(Boolean).sort((a, b) => a.score - b.score).slice(0, 14);
  hi = hits.length ? 0 : -1;
  box.innerHTML = hits.map((h, i) => {
    const s = h.s;
    const ttl = (s.num ? s.num + ' ' : '') + s.t;
    const body = s.b || '';
    const at = body.toLowerCase().indexOf(t);
    const sn = at >= 0 ? snippet(body, at, t.length) : '';
    const hl = (x) => x.replace(new RegExp('(' + t.replace(/[.*+?^\${}()|[\\]\\\\]/g, '\\\\$&') + ')', 'ig'), '<mark>$1</mark>');
    return '<div class="res' + (i === 0 ? ' on' : '') + '" data-i="' + i + '"><b>' + hl(ttl) + '</b><span class="rch">' + s.ch + ' · ' + s.ct + '</span>' + (sn ? '<span class="snip">' + hl(sn) + '</span>' : '') + '</div>';
  }).join('');
  box.classList.toggle('on', hits.length > 0);
}
function go(i) {
  const h = hits[i]; if (!h) return;
  const el = document.getElementById(h.s.id);
  if (!el) return;
  box.classList.remove('on');
  q.blur();
  el.scrollIntoView({ block: 'start' });
  const sec = el.closest('.chapter');
  if (sec) openChapter(sec.id);
  el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
}
q.addEventListener('input', () => search(q.value));
q.addEventListener('focus', () => { if (q.value.trim()) search(q.value); });
q.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { box.classList.remove('on'); q.blur(); return; }
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    if (!hits.length) return;
    hi = (hi + (e.key === 'ArrowDown' ? 1 : -1) + hits.length) % hits.length;
    $$('.res').forEach((r, i) => r.classList.toggle('on', i === hi));
    return;
  }
  if (e.key === 'Enter') { e.preventDefault(); go(hi); }
});
box.addEventListener('click', (e) => {
  const r = e.target.closest('.res'); if (!r) return;
  go(+r.dataset.i);
});
document.addEventListener('click', (e) => {
  if (!e.target.closest('.searchbox')) box.classList.remove('on');
});

// ── 快捷键 ────────────────────────────────────────────────────
document.addEventListener('keydown', (e) => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if ((e.key === '/' && !typing) || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k')) {
    e.preventDefault(); q.focus(); q.select();
  }
  if (e.key === 'Escape') document.body.classList.remove('nav-open');
});

// ── 复制代码 ──────────────────────────────────────────────────
$$('.copy').forEach((b) => b.addEventListener('click', async () => {
  const code = b.closest('.codewrap').querySelector('code').innerText;
  try { await navigator.clipboard.writeText(code); b.textContent = '已复制'; }
  catch { b.textContent = '复制失败'; }
  setTimeout(() => (b.textContent = '复制'), 1400);
}));

// ── 移动端目录 ────────────────────────────────────────────────
const hdr = document.querySelector('header.top');
function syncHdr() { document.documentElement.style.setProperty('--hdr', hdr.offsetHeight + 'px'); }
syncHdr();
addEventListener('resize', syncHdr, { passive: true });
if (document.fonts && document.fonts.ready) document.fonts.ready.then(syncHdr);

const menuBtn = $('#menu');
menuBtn.addEventListener('click', (e) => {
  e.stopPropagation();
  document.body.classList.toggle('nav-open');
});
document.querySelector('nav.rail').addEventListener('click', (e) => {
  if (e.target.closest('a') && innerWidth < 1024) document.body.classList.remove('nav-open');
});
// 点击遮罩（header 以下、rail 以外）关闭抽屉
document.addEventListener('click', (e) => {
  if (!document.body.classList.contains('nav-open') || innerWidth >= 1024) return;
  if (e.target.closest('nav.rail') || e.target.closest('#menu')) return;
  document.body.classList.remove('nav-open');
});

// ── 深链接：加载后二次定位（首屏字体/图片回流会推开锚点） ──────
function jumpToHash() {
  if (!location.hash) return;
  const el = document.querySelector(location.hash);
  if (!el) return;
  const sec = el.closest('.chapter');
  if (sec) openChapter(sec.id);
  el.scrollIntoView({ block: 'start' });
  el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
}
addEventListener('load', () => setTimeout(jumpToHash, 60));
addEventListener('hashchange', jumpToHash);

// ── 锚点跳转后展开对应章 ──────────────────────────────────────
function jump() {
  if (!location.hash) return;
  const el = document.getElementById(location.hash.slice(1));
  if (!el) return;
  const ch = el.closest('.chapter');
  if (ch) openChapter(ch.id);
}
addEventListener('hashchange', jump);
jump();
</script>
</body>
</html>`;

writeFileSync(join(specDir, "index.html"), html);
console.log(JSON.stringify({ chapters: chapters.length, sections: sections.length, lines: totalLines, bytes: Buffer.byteLength(html), out: join(specDir, "index.html") }));
