/* self-data-close · 图表内核（零依赖，浏览器 + Node 通用）
 * renderSVG(spec, lang) -> SVG 字符串；浏览器可 mountChart(container, spec, lang)。
 * 版式遵循平台纸面体系：发丝网格、无渐变、无阴影、数据直接标注、SVG 原生 <title> 提示。
 */
(function (global) {
  "use strict";

  var PALETTE = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];
  var MONO = "var(--font-mono)";
  var INK = "var(--ink)";
  var MUTED = "var(--muted)";
  var LINE = "var(--line)";
  var GRID = "var(--line)";
  var SURFACE = "var(--surface)";
  var OK = "var(--ok)";
  var WARN = "var(--warn)";
  var ERR = "var(--err)";

  function pick(label, lang) {
    if (label == null) return "";
    if (typeof label === "number") return String(label); // xTicks 等数值刻度直接转字符串，不走双语对象分支，否则 .zh/.en 都是 undefined 导致空标签
    if (typeof label === "string") return label;
    if (lang && label[lang] != null) return label[lang];
    return label.zh != null ? label.zh : label.en != null ? label.en : "";
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function fmtNum(v, digits) {
    if (v == null || !isFinite(v)) return "—";
    var d = digits == null ? 2 : digits;
    var s = Number(v).toFixed(d);
    if (d > 0) s = s.replace(/\.?0+$/, "");
    return s;
  }

  function textWidth(str, size) {
    var w = 0;
    var s = String(str || "");
    for (var i = 0; i < s.length; i++) {
      var c = s.charCodeAt(i);
      w += c > 0x2e7f ? size * 1.0 : size * 0.62;
    }
    return w;
  }

  function clipLabel(str, maxPx, size) {
    var s = String(str == null ? "" : str);
    if (textWidth(s, size) <= maxPx) return s;
    var out = "";
    for (var i = 0; i < s.length; i++) {
      if (textWidth(out + s[i] + "…", size) > maxPx) return out + "…";
      out += s[i];
    }
    return out + "…";
  }

  function niceTicks(min, max, count) {
    if (min === max) {
      var d = Math.abs(min) || 1;
      min = min - d / 2;
      max = max + d / 2;
    }
    var span = max - min;
    var step = Math.pow(10, Math.floor(Math.log10(span / Math.max(1, count - 1))));
    var err = (span / Math.max(1, count - 1)) / step;
    if (err >= 7.5) step *= 10;
    else if (err >= 3.5) step *= 5;
    else if (err >= 1.5) step *= 2;
    var lo = Math.floor(min / step) * step;
    var hi = Math.ceil(max / step) * step;
    var ticks = [];
    for (var v = lo; v <= hi + step / 2; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
    return { lo: lo, hi: hi, ticks: ticks };
  }

  function frame(spec, lang) {
    var opt = {
      w: spec.w || 720,
      h: spec.h || 300,
      pad: Object.assign({ l: 56, r: 20, t: 40, b: 44 }, spec.pad || {}),
    };
    var title = pick(spec.title, lang);
    var sub = pick(spec.sub, lang);
    var unit = pick(spec.unit, lang);
    var out = [];
    out.push(
      '<svg class="sdc-chart" role="img" viewBox="0 0 ' + opt.w + " " + opt.h + '" width="100%" height="auto" aria-label="' + esc(title) + '" preserveAspectRatio="xMidYMid meet">'
    );
    if (title) {
      out.push('<title>' + esc(title) + "</title>");
    }
    if (unit) {
      out.push('<desc>' + esc(unit) + "</desc>");
    }
    if (title) {
      out.push(
        '<text x="' + opt.pad.l + '" y="22" font-size="14" font-weight="600" fill="' + INK + '" font-family="var(--font-sans)">' + esc(title) + "</text>"
      );
    }
    if (sub) {
      out.push(
        '<text x="' + opt.pad.l + '" y="36" font-size="11" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(sub) + "</text>"
      );
    }
    if (unit) {
      out.push(
        '<text x="' + (opt.w - opt.pad.r) + '" y="22" font-size="11" fill="' + MUTED + '" text-anchor="end" font-family="var(--font-sans)">' + esc(unit) + "</text>"
      );
    }
    return { out: out, w: opt.w, h: opt.h, pad: opt.pad };
  }

  function mount(container, spec, lang) {
    if (!container) return;
    container.innerHTML = renderSVG(spec, lang || "zh");
    if (!container.__sdcTipBound) { bindTooltip(container); container.__sdcTipBound = true; } // 同一容器可能被重复 mount（刷新/轮询），只绑一次事件，避免监听器累加
  }

  var tipEl = null; // 全站只用一个浮层，省得每张图都新建一个节点
  function ensureTipEl() {
    if (tipEl && document.body.contains(tipEl)) return tipEl;
    tipEl = document.createElement("div");
    tipEl.className = "sdc-tooltip";
    tipEl.style.cssText = "position:fixed;z-index:9999;pointer-events:none;display:none;" +
      "background:var(--ink);color:var(--paper);font-family:var(--font-mono);font-size:11px;" +
      "padding:4px 8px;border-radius:3px;white-space:nowrap;box-shadow:0 2px 6px rgba(0,0,0,.18);";
    document.body.appendChild(tipEl);
    return tipEl;
  }

  function bindTooltip(container) {
    var el = ensureTipEl();
    container.addEventListener("mousemove", function (ev) {
      var t = ev.target.closest && ev.target.closest(".sdc-pt, .sdc-hit");
      if (!t || !t.hasAttribute("data-x")) { el.style.display = "none"; return; }
      var xl = t.getAttribute("data-xl") || "x";
      el.textContent = xl + "=" + t.getAttribute("data-x") + " · " + t.getAttribute("data-s") + "：" + t.getAttribute("data-y");
      el.style.left = (ev.clientX + 12) + "px";
      el.style.top = (ev.clientY - 10) + "px";
      el.style.display = "block";
    });
    container.addEventListener("mouseleave", function () {
      el.style.display = "none";
    });
  }

  function svgClose(f) {
    f.out.push("</svg>");
    return f.out.join("");
  }

  function legend(f, items, x, y) {
    var out = f.out;
    var cx = x;
    items.forEach(function (it, i) {
      var color = it.color || PALETTE[i % PALETTE.length];
      out.push('<rect x="' + cx + '" y="' + (y - 9) + '" width="9" height="9" fill="' + color + '" rx="1"/>');
      out.push(
        '<text x="' + (cx + 13) + '" y="' + (y - 2) + '" font-size="11" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(pick(it.name, f.lang)) + "</text>"
      );
      cx += 18 + textWidth(pick(it.name, f.lang), 11) + 16;
    });
  }

  function valueLabels(f, items, opts) {
    opts = opts || {};
    var out = f.out;
    items.forEach(function (it) {
      if (it.v == null || !isFinite(it.v)) return;
      var txt = (it.prefix || "") + fmtNum(it.v, it.digits == null ? (opts.digits != null ? opts.digits : 2) : it.digits) + (it.suffix || "");
      out.push(
        '<text x="' + it.x + '" y="' + it.y + '" text-anchor="' + (it.anchor || "middle") + '" font-size="11" fill="' + (it.color || INK) + '" font-family="' + MONO + '" font-weight="600">' + esc(txt) + "</text>"
      );
    });
  }

  // ── 基础文字/标记工具 ─────────────────────────────────────────────
  function axisY(f, scale, ticks) {
    var out = f.out;
    ticks.forEach(function (t) {
      var y = scale(t);
      out.push('<line x1="' + f.pad.l + '" y1="' + y + '" x2="' + (f.w - f.pad.r) + '" y2="' + y + '" stroke="' + GRID + '" stroke-width="0.5"/>');
      out.push(
        '<text x="' + (f.pad.l - 6) + '" y="' + (y + 3.5) + '" text-anchor="end" font-size="10" fill="' + MUTED + '" font-family="' + MONO + '">' + esc(fmtNum(t, 1)) + "</text>"
      );
    });
  }

  function axisX(f, labels, xOf, maxLabelPx) {
    var out = f.out;
    labels.forEach(function (lab, i) {
      var x = xOf(i);
      var s = clipLabel(pick(lab, f.lang), maxLabelPx, 10);
      out.push(
        '<text x="' + x + '" y="' + (f.h - 18) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)"><title>' + esc(pick(lab, f.lang)) + "</title>" + esc(s) + "</text>"
      );
    });
  }

  function tip(html, labelText) {
    return "<title>" + esc(labelText) + "</title>";
  }

  // ── 柱状图（纵向 / 横向）────────────────────────────────────────
  function barChart(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var data = Array.isArray(spec.data) ? spec.data : [];
    var horizontal = spec.horizontal;
    var cis = Array.isArray(spec.ci) ? spec.ci : [];
    var allV = data.map(function (d) { return d.v; });
    cis.forEach(function (c) {
      if (c && c.length === 2) allV.push(c[0], c[1]);
    });
    var maxV = spec.max != null ? spec.max : Math.max.apply(null, allV.concat([0]));
    var minV = spec.min != null ? spec.min : Math.min(0, Math.min.apply(null, allV));
    var scale = niceTicks(minV, maxV, 5);
    var out = f.out;
    var color = spec.color || PALETTE[0];

    if (horizontal) {
      var left = f.pad.l;
      var top = 48;
      var bottom = f.h - 16;
      var barH = Math.min(26, (bottom - top) / Math.max(1, data.length) - 6);
      var rowH = (bottom - top) / Math.max(1, data.length);
      var vmax = Math.max(Math.abs(scale.hi), Math.abs(scale.lo)) || 1;
      data.forEach(function (d, i) {
        var y = top + rowH * i + (rowH - barH) / 2;
        var w = (Math.max(0, d.v) / vmax) * (f.w - f.pad.r - left - 60);
        out.push('<text x="' + (left - 6) + '" y="' + (y + barH / 2 + 3.5) + '" text-anchor="end" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(d.name, lang), 90, 10)) + "</text>");
        out.push('<rect x="' + left + '" y="' + y + '" width="' + Math.max(1, w) + '" height="' + barH + '" fill="' + (d.color || color) + '" rx="1">' + tip("", pick(d.name, lang) + "：" + fmtNum(d.v, spec.digits)) + "</rect>");
        out.push('<text x="' + (left + Math.max(1, w) + 6) + '" y="' + (y + barH / 2 + 3.5) + '" font-size="10" fill="' + INK + '" font-family="' + MONO + '">' + esc(fmtNum(d.v, spec.digits)) + "</text>");
      });
      return svgClose(f);
    }

    var bw = (f.w - f.pad.l - f.pad.r) / Math.max(1, data.length);
    var inner = Math.min(bw * 0.62, 46);
    var y0 = f.h - f.pad.b;
    var scaleY = function (v) {
      return y0 - ((v - scale.lo) / (scale.hi - scale.lo)) * (y0 - 56);
    };
    axisY(f, scaleY, scale.ticks);
    if (spec.baseline != null) {
      var by = scaleY(spec.baseline);
      out.push('<line x1="' + f.pad.l + '" y1="' + by + '" x2="' + (f.w - f.pad.r) + '" y2="' + by + '" stroke="' + WARN + '" stroke-width="1" stroke-dasharray="4 3"/>');
      out.push('<text x="' + (f.w - f.pad.r) + '" y="' + (by - 4) + '" text-anchor="end" font-size="10" fill="' + WARN + '" font-family="var(--font-sans)">' + esc(pick(spec.baselineLabel || "基线", lang)) + " " + esc(fmtNum(spec.baseline, spec.digits)) + "</text>");
    }
    data.forEach(function (d, i) {
      var x = f.pad.l + bw * i + (bw - inner) / 2;
      var y = scaleY(d.v);
      var h = Math.max(0.5, y0 - y);
      out.push('<rect x="' + x + '" y="' + y + '" width="' + inner + '" height="' + h + '" fill="' + (d.color || color) + '" rx="1">' + tip("", pick(d.name, lang) + "：" + fmtNum(d.v, spec.digits)) + "</rect>");
    });
    if (cis.length === data.length) {
      data.forEach(function (d, i) {
        var c = cis[i];
        if (!c || c.length !== 2 || !isFinite(c[0]) || !isFinite(c[1])) return;
        var x = f.pad.l + bw * i + bw / 2;
        var yLo = scaleY(c[0]), yHi = scaleY(c[1]);
        out.push('<line x1="' + x + '" y1="' + yHi + '" x2="' + x + '" y2="' + yLo + '" stroke="' + MUTED + '" stroke-width="1"/>');
        out.push('<line x1="' + (x - 4) + '" y1="' + yHi + '" x2="' + (x + 4) + '" y2="' + yHi + '" stroke="' + MUTED + '" stroke-width="1"/>');
        out.push('<line x1="' + (x - 4) + '" y1="' + yLo + '" x2="' + (x + 4) + '" y2="' + yLo + '" stroke="' + MUTED + '" stroke-width="1"/>');
      });
    }
    axisX(f, data.map(function (d) { return d.name; }), function (i) { return f.pad.l + bw * i + bw / 2; }, Math.max(40, bw - 6));
    valueLabels(f, data.map(function (d, i) {
      return { x: f.pad.l + bw * i + bw / 2, y: scaleY(d.v) - 5, v: d.v, digits: spec.digits, color: INK };
    }));
    return svgClose(f);
  }

  // ── 分组柱状图 ──────────────────────────────────────────────────
  function groupedBar(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var cats = spec.categories || [];
    var series = spec.series || [];
    var vals = [].concat.apply([], series.map(function (s) { return s.values || []; }));
    var scale = niceTicks(Math.min(0, Math.min.apply(null, vals)), Math.max.apply(null, vals), 5);
    var out = f.out;
    var y0 = f.h - f.pad.b;
    var scaleY = function (v) {
      return y0 - ((v - scale.lo) / (scale.hi - scale.lo)) * (y0 - 56);
    };
    axisY(f, scaleY, scale.ticks);
    var bw = (f.w - f.pad.l - f.pad.r) / Math.max(1, cats.length);
    var gw = bw * 0.72;
    var sw = gw / Math.max(1, series.length);
    var bw2 = Math.min(sw * 0.72, 26);
    cats.forEach(function (c, i) {
      series.forEach(function (s, j) {
        var v = (s.values || [])[i];
        if (v == null) return;
        var x = f.pad.l + bw * i + (bw - gw) / 2 + sw * j + (sw - bw2) / 2;
        var y = scaleY(v);
        out.push('<rect x="' + x + '" y="' + y + '" width="' + bw2 + '" height="' + Math.max(0.5, y0 - y) + '" fill="' + (s.color || PALETTE[j % PALETTE.length]) + '" rx="1">' + tip("", pick(s.name, lang) + " · " + pick(c, lang) + "：" + fmtNum(v, spec.digits)) + "</rect>");
      });
    });
    axisX(f, cats, function (i) { return f.pad.l + bw * i + bw / 2; }, Math.max(40, bw - 6));
    legend(f, series.map(function (s, j) { return { name: s.name, color: s.color || PALETTE[j % PALETTE.length] }; }), f.pad.l, 50);
    return svgClose(f);
  }

  // ── 堆叠 / 百分比堆叠 ───────────────────────────────────────────
  function stackedBar(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var cats = spec.categories || [];
    var series = spec.series || [];
    var percent = spec.percent;
    var totals = cats.map(function (_, i) {
      return series.reduce(function (a, s) { return a + (s.values && s.values[i] || 0); }, 0);
    });
    var maxV = percent ? 100 : Math.max.apply(null, totals);
    var scale = niceTicks(0, maxV, 5);
    var out = f.out;
    var y0 = f.h - f.pad.b;
    var scaleY = function (v) {
      return y0 - ((v - scale.lo) / (scale.hi - scale.lo)) * (y0 - 56);
    };
    axisY(f, scaleY, scale.ticks);
    var bw = (f.w - f.pad.l - f.pad.r) / Math.max(1, cats.length);
    var inner = Math.min(bw * 0.6, 52);
    cats.forEach(function (_, i) {
      var acc = 0;
      var total = totals[i] || 1;
      series.forEach(function (s, j) {
        var raw = (s.values && s.values[i]) || 0;
        var v = percent ? (raw / total) * 100 : raw;
        var x = f.pad.l + bw * i + (bw - inner) / 2;
        var yTop = scaleY(acc + v);
        var yBot = scaleY(acc);
        out.push('<rect x="' + x + '" y="' + yTop + '" width="' + inner + '" height="' + Math.max(0.5, yBot - yTop) + '" fill="' + (s.color || PALETTE[j % PALETTE.length]) + '">' + tip("", pick(s.name, lang) + " · " + pick(cats[i], lang) + "：" + fmtNum(raw, spec.digits) + (percent ? "（" + fmtNum(v, 1) + "%）" : "")) + "</rect>");
        acc += v;
      });
    });
    axisX(f, cats, function (i) { return f.pad.l + bw * i + bw / 2; }, Math.max(40, bw - 6));
    legend(f, series.map(function (s, j) { return { name: s.name, color: s.color || PALETTE[j % PALETTE.length] }; }), f.pad.l, 50);
    return svgClose(f);
  }

  // ── 折线图（含面积/step/PR）─────────────────────────────────────
  function lineChart(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var series = spec.series || [];
    var xvals = spec.x || [];
    var xs = xvals.length ? xvals : series.map(function (s) { return (s.values || []).map(function (_, i) { return i; }); })[0] || [];
    var allY = [].concat.apply([], series.map(function (s) { return s.values || []; })).filter(function (v) { return v != null && isFinite(v); });
    if (!allY.length) allY = [0, 1];
    var y0 = spec.y0 != null ? spec.y0 : Math.min.apply(null, allY);
    var y1 = spec.y1 != null ? spec.y1 : Math.max.apply(null, allY);
    var scale = niceTicks(y0, y1, 5);
    var x0 = Math.min.apply(null, xs.length ? xs : [0]);
    var x1 = Math.max.apply(null, xs.length ? xs : [1]);
    if (x0 === x1) x1 = x0 + 1;
    var out = f.out;
    var y0p = f.h - f.pad.b;
    var scaleY = function (v) { return y0p - ((v - scale.lo) / (scale.hi - scale.lo)) * (y0p - 56); };
    var scaleX = function (v) { return f.pad.l + ((v - x0) / (x1 - x0)) * (f.w - f.pad.l - f.pad.r); };
    axisY(f, scaleY, scale.ticks);
    var xTicks = spec.xTicks || xs;
    axisX(f, xTicks, function (i) { return scaleX(xTicks[i]); }, 60);
    series.forEach(function (s, j) {
      var color = s.color || PALETTE[j % PALETTE.length];
      // 缺失值（null）断线，不画成 0
      var pts = (s.values || []).map(function (v, i) {
        return v == null || !isFinite(v) ? null : [scaleX(spec.x && spec.x[i] != null ? spec.x[i] : xs[i] || i), scaleY(v)];
      });
      if (!pts.some(Boolean)) return;
      var pen = false;
      var d = pts.map(function (p) { if (!p) { pen = false; return ""; } var c = (pen ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1); pen = true; return c; }).filter(Boolean).join(" ");
      if (spec.fill) {
        var real = pts.filter(Boolean);
        var area = d + " L" + real[real.length - 1][0].toFixed(1) + " " + y0p + " L" + real[0][0].toFixed(1) + " " + y0p + " Z";
        out.push('<path d="' + area + '" fill="' + color + '" fill-opacity="0.10" stroke="none"/>');
      }
      out.push('<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>');
      out.push('<path class="sdc-hit" d="' + d + '" fill="none" stroke="transparent" stroke-width="14" stroke-linejoin="round" stroke-linecap="round" style="pointer-events:stroke"/>'); // 加宽的透明命中带，鼠标落在线段附近也能触发提示，不止是精确落在圆点上
      (s.values || []).forEach(function (v, i) {
        var p = pts[i];
        if (!p) return;
        var xVal = spec.x && spec.x[i] != null ? spec.x[i] : xs[i];
        var xLabel = pick(spec.xLabel, lang) || "x";
        out.push('<circle class="sdc-pt" cx="' + p[0] + '" cy="' + p[1] + '" r="2.6" fill="' + SURFACE + '" stroke="' + color + '" stroke-width="1.6" data-x="' + esc(fmtNum(xVal, 0)) + '" data-y="' + esc(fmtNum(v, spec.digits)) + '" data-s="' + esc(pick(s.name, lang)) + '" data-xl="' + esc(xLabel) + '">' + tip("", xLabel + "=" + fmtNum(xVal, 0) + " · " + pick(s.name, lang) + "：" + fmtNum(v, spec.digits)) + "</circle>");
        out.push('<circle class="sdc-hit" cx="' + p[0] + '" cy="' + p[1] + '" r="9" fill="transparent" data-x="' + esc(fmtNum(xVal, 0)) + '" data-y="' + esc(fmtNum(v, spec.digits)) + '" data-s="' + esc(pick(s.name, lang)) + '" data-xl="' + esc(xLabel) + '">' + tip("", xLabel + "=" + fmtNum(xVal, 0) + " · " + pick(s.name, lang) + "：" + fmtNum(v, spec.digits)) + "</circle>"); // 扩大命中半径到9px，原来2.6px太小难悬停到
      });
    });
    legend(f, series.map(function (s, j) { return { name: s.name, color: s.color || PALETTE[j % PALETTE.length] }; }), f.pad.l, 50);
    return svgClose(f);
  }

  // ── 散点图 ─────────────────────────────────────────────────────
  function scatter(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var pts = spec.points || [];
    var xv = pts.map(function (p) { return p.x; });
    var yv = pts.map(function (p) { return p.y; });
    var sy = niceTicks(Math.min(0, Math.min.apply(null, yv)), Math.max.apply(null, yv), 5);
    var y0p = f.h - f.pad.b;
    var scaleY = function (v) { return y0p - ((v - sy.lo) / (sy.hi - sy.lo)) * (y0p - 56); };
    var xMin = Math.min.apply(null, xv), xMax = Math.max.apply(null, xv);
    if (xMin === xMax) xMax = xMin + 1;
    var scaleX = function (v) { return f.pad.l + ((v - xMin) / (xMax - xMin)) * (f.w - f.pad.l - f.pad.r); };
    var out = f.out;
    axisY(f, scaleY, sy.ticks);
    pts.forEach(function (p, i) {
      var color = p.color || PALETTE[i % PALETTE.length];
      out.push('<circle cx="' + scaleX(p.x).toFixed(1) + '" cy="' + scaleY(p.y).toFixed(1) + '" r="' + (p.r || 4) + '" fill="' + color + '" fill-opacity="0.75" stroke="' + SURFACE + '" stroke-width="1">' + tip("", pick(p.name, lang) + "：(x=" + fmtNum(p.x, 1) + ", y=" + fmtNum(p.y, spec.digits) + ")") + "</circle>");
    });
    legend(f, (spec.legend || []).map(function (l, i) { return { name: l.name, color: l.color || PALETTE[i % PALETTE.length] }; }), f.pad.l, 50);
    return svgClose(f);
  }

  // ── 直方图 ─────────────────────────────────────────────────────
  function histogram(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var values = spec.values || [];
    var bins = spec.bins || Math.min(20, Math.max(4, Math.ceil(Math.sqrt(values.length))));
    var min = values.length ? Math.min.apply(null, values) : 0;
    var max = values.length ? Math.max.apply(null, values) : 1;
    if (min === max) max = min + 1;
    var step = (max - min) / bins;
    var counts = new Array(bins).fill(0);
    var labels = [];
    values.forEach(function (v) {
      var idx = Math.min(bins - 1, Math.floor((v - min) / step));
      counts[idx] += 1;
    });
    for (var i = 0; i < bins; i++) {
      labels.push(fmtNum(min + step * i, spec.digits == null ? 1 : spec.digits) + "–" + fmtNum(min + step * (i + 1), spec.digits == null ? 1 : spec.digits));
    }
    return barChart(Object.assign({}, spec, {
      data: counts.map(function (c, i) { return { name: labels[i], v: c }; }),
      yLabel: spec.countLabel || "数量",
      color: spec.color || PALETTE[0],
      horizontal: false,
    }), lang);
  }

  // ── 环形图 ─────────────────────────────────────────────────────
  function donut(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var data = spec.data || [];
    var total = data.reduce(function (a, d) { return a + (d.v || 0); }, 0) || 1;
    var cx = 200;
    var cy = (f.h + 40) / 2;
    var R = Math.min(f.h, 300) / 2 - 26;
    var r = R * 0.62;
    var out = f.out;
    var acc = -Math.PI / 2;
    data.forEach(function (d, i) {
      var frac = (d.v || 0) / total;
      if (frac <= 0) return;
      var a0 = acc;
      var a1 = acc + frac * Math.PI * 2;
      var large = a1 - a0 > Math.PI ? 1 : 0;
      var x0 = cx + R * Math.cos(a0), y0 = cy + R * Math.sin(a0);
      var x1 = cx + R * Math.cos(a1), y1 = cy + R * Math.sin(a1);
      var xi1 = cx + r * Math.cos(a1), yi1 = cy + r * Math.sin(a1);
      var xi0 = cx + r * Math.cos(a0), yi0 = cy + r * Math.sin(a0);
      var color = d.color || PALETTE[i % PALETTE.length];
      out.push('<path d="M' + x0.toFixed(1) + " " + y0.toFixed(1) + " A" + R + " " + R + " 0 " + large + " 1 " + x1.toFixed(1) + " " + y1.toFixed(1) + " L" + xi1.toFixed(1) + " " + yi1.toFixed(1) + " A" + r + " " + r + " 0 " + large + " 0 " + xi0.toFixed(1) + " " + yi0.toFixed(1) + ' Z" fill="' + color + '">' + tip("", pick(d.name, lang) + "：" + fmtNum(d.v, spec.digits) + "（" + fmtNum(frac * 100, 1) + "%）") + "</path>");
      acc = a1;
    });
    out.push('<text x="' + cx + '" y="' + (cy - 2) + '" text-anchor="middle" font-size="22" font-weight="600" fill="' + INK + '" font-family="' + MONO + '">' + esc(fmtNum(total, spec.digits)) + "</text>");
    out.push('<text x="' + cx + '" y="' + (cy + 16) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(pick(spec.centerLabel || "合计", lang)) + "</text>");
    var lx = 380;
    var ly = 60;
    data.forEach(function (d, i) {
      var color = d.color || PALETTE[i % PALETTE.length];
      out.push('<rect x="' + lx + '" y="' + (ly - 9) + '" width="10" height="10" fill="' + color + '" rx="1"/>');
      out.push('<text x="' + (lx + 16) + '" y="' + (ly - 1) + '" font-size="12" fill="' + INK + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(d.name, lang), 160, 12)) + "</text>");
      out.push('<text x="' + (lx + 16) + '" y="' + (ly + 14) + '" font-size="10" fill="' + MUTED + '" font-family="' + MONO + '">' + esc(fmtNum(d.v, spec.digits)) + " · " + esc(fmtNum(((d.v || 0) / total) * 100, 1)) + "%</text>");
      ly += 34;
    });
    return svgClose(f);
  }

  // ── 热力矩阵 ───────────────────────────────────────────────────
  function heatmap(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var rows = spec.rows || [];
    var cols = spec.cols || [];
    var values = spec.values || [];
    var vmax = spec.max != null ? spec.max : Math.max.apply(null, [].concat.apply([], values).concat([1]));
    var out = f.out;
    var left = f.pad.l;
    var top = 64;
    var cw = (f.w - f.pad.r - left) / Math.max(1, cols.length);
    var ch = (f.h - f.pad.b - top) / Math.max(1, rows.length);
    cols.forEach(function (c, j) {
      out.push('<text x="' + (left + cw * j + cw / 2) + '" y="' + (top - 8) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(c, lang), cw - 6, 10)) + "<title>" + esc(pick(c, lang)) + "</title></text>");
    });
    rows.forEach(function (r, i) {
      out.push('<text x="' + (left - 6) + '" y="' + (top + ch * i + ch / 2 + 3.5) + '" text-anchor="end" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(r, lang), 90, 10)) + "<title>" + esc(pick(r, lang)) + "</title></text>");
      cols.forEach(function (c, j) {
        var v = (values[i] || [])[j];
        var t = v == null ? 0 : Math.max(0, Math.min(1, v / vmax));
        out.push('<rect x="' + (left + cw * j) + '" y="' + (top + ch * i) + '" width="' + (cw - 2) + '" height="' + (ch - 2) + '" fill="' + PALETTE[0] + '" fill-opacity="' + (0.08 + t * 0.84).toFixed(2) + '">' + tip("", pick(r, lang) + " × " + pick(c, lang) + "：" + fmtNum(v, spec.digits)) + "</rect>");
      });
    });
    return svgClose(f);
  }

  // ── 瀑布图（差值）───────────────────────────────────────────────
  function waterfall(spec, lang) {
    var f = frame(spec, lang);
    f.lang = lang;
    var steps = spec.steps || [];
    var vals = steps.map(function (s) { return s.value; });
    var lo = Math.min(0, Math.min.apply(null, vals.concat([0])));
    var hi = Math.max.apply(null, vals.concat([1]));
    var scale = niceTicks(lo, hi, 5);
    var out = f.out;
    var y0p = f.h - f.pad.b;
    var scaleY = function (v) { return y0p - ((v - scale.lo) / (scale.hi - scale.lo)) * (y0p - 56); };
    axisY(f, scaleY, scale.ticks);
    var bw = (f.w - f.pad.l - f.pad.r) / Math.max(1, steps.length);
    var inner = Math.min(bw * 0.56, 44);
    var acc = spec.start || 0;
    var zeroY = scaleY(0);
    out.push('<line x1="' + f.pad.l + '" y1="' + zeroY + '" x2="' + (f.w - f.pad.r) + '" y2="' + zeroY + '" stroke="' + LINE + '" stroke-width="1"/>');
    steps.forEach(function (s, i) {
      var x = f.pad.l + bw * i + (bw - inner) / 2;
      var v = s.value || 0;
      var yFrom = scaleY(acc);
      var yTo = scaleY(acc + v);
      var yTop = Math.min(yFrom, yTo);
      var h = Math.abs(yFrom - yTo);
      var color = s.color || (v < 0 ? ERR : v > 0 ? OK : MUTED);
      out.push('<rect x="' + x + '" y="' + yTop + '" width="' + inner + '" height="' + Math.max(0.5, h) + '" fill="' + color + '" fill-opacity="0.85">' + tip("", pick(s.name, lang) + "：" + (v >= 0 ? "+" : "") + fmtNum(v, spec.digits)) + "</rect>");
      var mid = yTop;
      out.push('<text x="' + (x + inner / 2) + '" y="' + (mid - 5) + '" text-anchor="middle" font-size="10" fill="' + INK + '" font-family="' + MONO + '">' + esc((v >= 0 ? "+" : "") + fmtNum(v, spec.digits)) + "</text>");
      acc += v;
    });
    axisX(f, steps.map(function (s) { return s.name; }), function (i) { return f.pad.l + bw * i + bw / 2; }, Math.max(40, bw - 6));
    return svgClose(f);
  }

  // ── 仪表（单值 vs 阈值）────────────────────────────────────────
  function gauge(spec, lang) {
    var f = frame(spec, lang || "zh");
    f.lang = lang;
    var v = spec.value;
    var min = spec.min != null ? spec.min : 0;
    var max = spec.max != null ? spec.max : 1;
    var cx = f.w / 2;
    var cy = f.h - 60;
    var R = Math.min(f.w / 2 - 40, f.h - 100);
    var out = f.out;
    var arc = function (frac, color, sw) {
      var a0 = Math.PI;
      var a1 = Math.PI + Math.PI * Math.max(0, Math.min(1, frac));
      var x0 = cx + R * Math.cos(a0), y0 = cy + R * Math.sin(a0);
      var x1 = cx + R * Math.cos(a1), y1 = cy + R * Math.sin(a1);
      var large = a1 - a0 > Math.PI ? 1 : 0;
      out.push('<path d="M' + x0.toFixed(1) + " " + y0.toFixed(1) + " A" + R + " " + R + " 0 " + large + " 1 " + x1.toFixed(1) + " " + y1.toFixed(1) + '" fill="none" stroke="' + color + '" stroke-width="' + sw + '" stroke-linecap="butt"/>');
    };
    arc(1, LINE, 16);
    var frac = (v - min) / (max - min || 1);
    arc(frac, spec.color || (frac < 0 ? ERR : OK), 16);
    if (spec.threshold != null) {
      var tf = (spec.threshold - min) / (max - min || 1);
      var ta = Math.PI + Math.PI * tf;
      out.push('<line x1="' + (cx + R * Math.cos(ta)).toFixed(1) + '" y1="' + (cy + R * Math.sin(ta)).toFixed(1) + '" x2="' + (cx + (R - 10) * Math.cos(ta)).toFixed(1) + '" y2="' + (cy + (R - 10) * Math.sin(ta)).toFixed(1) + '" stroke="' + WARN + '" stroke-width="2"/>');
    }
    out.push('<text x="' + cx + '" y="' + (cy - 22) + '" text-anchor="middle" font-size="30" font-weight="600" fill="' + INK + '" font-family="' + MONO + '">' + esc(spec.valueLabel || fmtNum(v, spec.digits)) + "</text>");
    out.push('<text x="' + cx + '" y="' + (cy - 2) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(pick(spec.label || "", lang)) + "</text>");
    out.push('<text x="' + (cx - R - 4) + '" y="' + (cy + 16) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="' + MONO + '">' + esc(fmtNum(min, spec.digits)) + "</text>");
    out.push('<text x="' + (cx + R + 4) + '" y="' + (cy + 16) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="' + MONO + '">' + esc(fmtNum(max, spec.digits)) + "</text>");
    return svgClose(f);
  }

  // ── 微图（sparkline）──────────────────────────────────────────
  function sparkline(spec, lang) {
    var f = frame(Object.assign({}, spec, { h: 60, w: spec.w || 220, pad: { l: 6, r: 6, t: 8, b: 8 } }), lang);
    f.lang = lang;
    var vals = spec.values || [];
    if (!vals.length) return svgClose(f);
    var min = Math.min.apply(null, vals), max = Math.max.apply(null, vals);
    if (min === max) max = min + 1;
    var x0 = f.pad.l, x1 = f.w - f.pad.r, y0 = f.h - f.pad.b, y1 = f.pad.t + 6;
    var scaleY = function (v) { return y0 - ((v - min) / (max - min)) * (y0 - y1); };
    var pts = vals.map(function (v, i) { return [(x0 + ((x1 - x0) * i) / Math.max(1, vals.length - 1)), scaleY(v)]; });
    var d = pts.map(function (p, i) { return (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1); }).join(" ");
    var area = d + " L" + x1 + " " + y0 + " L" + x0 + " " + y0 + " Z";
    f.out.push('<path d="' + area + '" fill="' + (spec.color || PALETTE[0]) + '" fill-opacity="0.12" stroke="none"/>');
    f.out.push('<path d="' + d + '" fill="none" stroke="' + (spec.color || PALETTE[0]) + '" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/>');
    f.out.push('<circle cx="' + pts[pts.length - 1][0].toFixed(1) + '" cy="' + pts[pts.length - 1][1].toFixed(1) + '" r="2.4" fill="' + (spec.color || PALETTE[0]) + '"/>');
    if (spec.title) {
      f.out.push('<text x="' + x0 + '" y="' + f.pad.t + 2 + '" font-size="9" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(pick(spec.title, lang)) + "</text>");
    }
    return svgClose(f);
  }

  // ── 甘特图（流水线执行时间轴）spec.tasks=[{name, start(s), dur(s), status:'ok'|'warn'|'fail'|'skip', note}] ──
  function gantt(spec, lang) {
    var tasks = spec.tasks || [];
    var rowH = 22;
    var f = frame(Object.assign({}, spec, { h: spec.h || 64 + rowH * Math.max(1, tasks.length) + 28, pad: Object.assign({ l: 110, r: 70, t: 40, b: 28 }, spec.pad || {}) }), lang);
    f.lang = lang;
    var out = f.out;
    var total = spec.total || Math.max.apply(null, tasks.map(function (t) { return (t.start || 0) + (t.dur || 0); }).concat([1]));
    var left = f.pad.l, right = f.w - f.pad.r, top = 52;
    var sx = function (s) { return left + (s / total) * (right - left); };
    var col = { ok: OK, warn: WARN, fail: ERR, skip: LINE };
    // 刻度取整：<2 分钟按 15/30 秒，否则按 1/2/5/10 分钟
    var steps = [15, 30, 60, 120, 300, 600, 1200, 1800];
    var stepS = steps.find(function (s) { return total / s <= 7; }) || 3600;
    var ticks = [];
    for (var tv = 0; tv <= total + 1e-6; tv += stepS) ticks.push(tv);
    ticks.forEach(function (t) {
      var x = sx(t);
      out.push('<line x1="' + x + '" y1="' + (top - 4) + '" x2="' + x + '" y2="' + (top + rowH * tasks.length) + '" stroke="' + GRID + '" stroke-width="0.5"/>');
      out.push('<text x="' + x + '" y="' + (top + rowH * tasks.length + 14) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="' + MONO + '">' + esc(t === 0 ? "0" : t % 60 === 0 ? t / 60 + " 分" : t >= 60 ? Math.floor(t / 60) + "分" + (t % 60) + "秒" : t + " 秒") + "</text>");
    });
    tasks.forEach(function (t, i) {
      var y = top + rowH * i;
      out.push('<text x="' + (left - 8) + '" y="' + (y + 14) + '" text-anchor="end" font-size="11" fill="' + INK + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(t.name, lang), left - 14, 11)) + "</text>");
      if (t.status === "skip") {
        out.push('<text x="' + (left + 4) + '" y="' + (y + 14) + '" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">未执行</text>');
        return;
      }
      var x = sx(t.start || 0), w = Math.max(2, sx((t.start || 0) + (t.dur || 0)) - x);
      out.push('<rect x="' + x + '" y="' + (y + 4) + '" width="' + w + '" height="' + (rowH - 8) + '" fill="' + (col[t.status] || PALETTE[0]) + '" fill-opacity="0.85" rx="1">' + tip("", pick(t.name, lang) + "：" + fmtNum(t.dur, 0) + " 秒" + (t.note ? " · " + t.note : "")) + "</rect>");
      var lab = (t.dur >= 60 ? Math.floor(t.dur / 60) + "m" + String(Math.round(t.dur % 60)).padStart(2, "0") + "s" : Math.round(t.dur) + "s") + (t.note ? " · " + t.note : "");
      out.push('<text x="' + (x + w + 5) + '" y="' + (y + 14) + '" font-size="10" fill="' + MUTED + '" font-family="' + MONO + '">' + esc(lab) + "</text>");
    });
    return svgClose(f);
  }

  // ── 点估计 + 置信区间（横向森林图）spec.rows=[{name, v, ci:[lo,hi], group}]，spec.ref=参考线（默认 0），spec.band=[lo,hi] 阈值带 ──
  function forest(spec, lang) {
    var rows = spec.rows || [];
    var rowH = 22;
    var groups = [];
    rows.forEach(function (r) { if (r.group && groups.indexOf(r.group) < 0) groups.push(r.group); });
    var f = frame(Object.assign({}, spec, { h: spec.h || 60 + rowH * rows.length + groups.length * 8 + 30, pad: Object.assign({ l: 150, r: 90, t: 40, b: 28 }, spec.pad || {}) }), lang);
    f.lang = lang;
    var out = f.out;
    var vals = [spec.ref != null ? spec.ref : 0];
    rows.forEach(function (r) { vals.push(r.v); if (r.ci) vals.push(r.ci[0], r.ci[1]); });
    if (spec.band) vals.push(spec.band[0], spec.band[1]);
    var sc = niceTicks(Math.min.apply(null, vals), Math.max.apply(null, vals), 6);
    var left = f.pad.l, right = f.w - f.pad.r, top = 52;
    var sx = function (v) { return left + ((v - sc.lo) / (sc.hi - sc.lo)) * (right - left); };
    var bottom = top + rowH * rows.length + groups.length * 8;
    if (spec.band) out.push('<rect x="' + sx(spec.band[0]) + '" y="' + (top - 4) + '" width="' + Math.max(1, sx(spec.band[1]) - sx(spec.band[0])) + '" height="' + (bottom - top + 4) + '" fill="' + WARN + '" fill-opacity="0.08"/>');
    sc.ticks.forEach(function (t) {
      out.push('<line x1="' + sx(t) + '" y1="' + (top - 4) + '" x2="' + sx(t) + '" y2="' + bottom + '" stroke="' + GRID + '" stroke-width="0.5"/>');
      out.push('<text x="' + sx(t) + '" y="' + (bottom + 14) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '" font-family="' + MONO + '">' + esc(fmtNum(t, 3)) + "</text>");
    });
    var ref = spec.ref != null ? spec.ref : 0;
    out.push('<line x1="' + sx(ref) + '" y1="' + (top - 6) + '" x2="' + sx(ref) + '" y2="' + bottom + '" stroke="' + INK + '" stroke-width="1"/>');
    var y = top, lastG = null;
    rows.forEach(function (r) {
      if (r.group && r.group !== lastG) { if (lastG !== null) y += 8; lastG = r.group; out.push('<text x="8" y="' + (y + 14) + '" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(pick(r.group, lang)) + "</text>"); }
      var sig = r.ci ? (r.ci[1] < ref ? "neg" : r.ci[0] > ref ? "pos" : "ns") : "ns";
      var c = r.color || (sig === "neg" ? ERR : sig === "pos" ? OK : MUTED);
      out.push('<text x="' + (left - 8) + '" y="' + (y + 14) + '" text-anchor="end" font-size="11" fill="' + INK + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(r.name, lang), left - 60, 11)) + "</text>");
      if (r.ci) out.push('<line x1="' + sx(r.ci[0]) + '" y1="' + (y + 11) + '" x2="' + sx(r.ci[1]) + '" y2="' + (y + 11) + '" stroke="' + c + '" stroke-width="2"/>' +
        '<line x1="' + sx(r.ci[0]) + '" y1="' + (y + 7) + '" x2="' + sx(r.ci[0]) + '" y2="' + (y + 15) + '" stroke="' + c + '" stroke-width="1.5"/>' +
        '<line x1="' + sx(r.ci[1]) + '" y1="' + (y + 7) + '" x2="' + sx(r.ci[1]) + '" y2="' + (y + 15) + '" stroke="' + c + '" stroke-width="1.5"/>');
      out.push('<rect x="' + (sx(r.v) - 4) + '" y="' + (y + 7) + '" width="8" height="8" fill="' + c + '">' + tip("", pick(r.name, lang) + "：" + fmtNum(r.v, 4) + (r.ci ? "，95% CI [" + fmtNum(r.ci[0], 4) + ", " + fmtNum(r.ci[1], 4) + "]" : "")) + "</rect>");
      out.push('<text x="' + (right + 6) + '" y="' + (y + 14) + '" font-size="10" fill="' + c + '" font-family="' + MONO + '">' + esc((r.v > 0 ? "+" : "") + fmtNum(r.v, 4)) + (r.note ? " " + esc(r.note) : "") + "</text>");
      y += rowH;
    });
    return svgClose(f);
  }

  // ── 状态矩阵（可信度热力图）spec.rows, spec.cols, spec.cells[i][j] ∈ ok|warn|fail|na ──
  function statusGrid(spec, lang) {
    var rows = spec.rows || [], cols = spec.cols || [];
    var ch = 20;
    var f = frame(Object.assign({}, spec, { h: spec.h || 110 + ch * rows.length, pad: Object.assign({ l: 110, r: 16, t: 40, b: 16 }, spec.pad || {}) }), lang);
    f.lang = lang;
    var out = f.out;
    var left = f.pad.l, top = 92;
    var cw = (f.w - f.pad.r - left) / Math.max(1, cols.length);
    var col = { ok: OK, warn: WARN, fail: ERR, na: LINE };
    var mark = { ok: "✓", warn: "!", fail: "✗", na: "" };
    cols.forEach(function (c, j) {
      var x = left + cw * j + cw / 2;
      out.push('<text transform="translate(' + x + "," + (top - 6) + ') rotate(-35)" font-size="10" fill="' + MUTED + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(c, lang), 92, 10)) + "<title>" + esc(pick(c, lang)) + "</title></text>");
    });
    rows.forEach(function (r, i) {
      var y = top + ch * i;
      out.push('<text x="' + (left - 8) + '" y="' + (y + 14) + '" text-anchor="end" font-size="11" fill="' + INK + '" font-family="var(--font-sans)">' + esc(clipLabel(pick(r, lang), left - 14, 11)) + "</text>");
      cols.forEach(function (c, j) {
        var s = ((spec.cells || [])[i] || [])[j] || "na";
        var d = ((spec.details || [])[i] || [])[j] || "";
        out.push('<rect x="' + (left + cw * j + 1) + '" y="' + (y + 1) + '" width="' + (cw - 2) + '" height="' + (ch - 2) + '" fill="' + col[s] + '" fill-opacity="' + (s === "na" ? 0.25 : s === "ok" ? 0.35 : 0.8) + '">' + tip("", pick(r, lang) + " × " + pick(c, lang) + "：" + (d || s)) + "</rect>");
        if (mark[s]) out.push('<text x="' + (left + cw * j + cw / 2) + '" y="' + (y + 14) + '" text-anchor="middle" font-size="11" fill="' + (s === "ok" ? OK : SURFACE) + '" font-weight="700" pointer-events="none">' + mark[s] + "</text>");
      });
    });
    return svgClose(f);
  }

  var KINDS = {
    gantt: gantt,
    forest: forest,
    "status-grid": statusGrid,
    bar: barChart,
    "grouped-bar": groupedBar,
    "stacked-bar": stackedBar,
    line: lineChart,
    area: function (spec, lang) { return lineChart(Object.assign({}, spec, { fill: true }), lang); },
    scatter: scatter,
    histogram: histogram,
    donut: donut,
    heatmap: heatmap,
    waterfall: waterfall,
    gauge: gauge,
    "pr-curve": function (spec, lang) {
      return lineChart(Object.assign({}, spec, {
        xTicks: spec.x || [],
        y0: 0,
        y1: 1,
        fill: true,
      }), lang);
    },
    "error-bar": function (spec, lang) { return barChart(Object.assign({}, spec, {}), lang); },
    sparkline: sparkline,
  };

  function renderSVG(spec, lang) {
    var kind = spec && spec.kind;
    var fn = KINDS[kind];
    if (!fn) return '<svg class="sdc-chart" viewBox="0 0 720 300" width="100%"><text x="16" y="32" font-size="12" fill="var(--muted)">图表类型未知：' + esc(kind) + "</text></svg>";
    return fn(spec, lang || "zh");
  }

  var api = { renderSVG: renderSVG, mount: mount };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (global) global.SDCCharts = api;
})(typeof window !== "undefined" ? window : typeof globalThis !== "undefined" ? globalThis : this);
