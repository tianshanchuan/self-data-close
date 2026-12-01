#!/usr/bin/env node
// 基准图采集器：用 CDP 强制视口，避免 headless 窗口最小宽度导致的裁切假象。
// 用法：node capture.mjs <route> <width> <height> <outfile>
// 例：  node capture.mjs "#/overview" 1440 900 assets/screens/V01-overview-1440.png
import { spawn } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = "http://127.0.0.1:8400";
const [route = "#/overview", w = "1440", h = "900", out = "shot.png"] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const proc = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--hide-scrollbars",
  "--remote-debugging-port=9333", "--window-size=1600,1000", "about:blank",
], { stdio: "ignore" });

try {
  await sleep(2500);
  const targets = await (await fetch("http://127.0.0.1:9333/json")).json();
  const page = targets.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let seq = 0;
  const pend = new Map();
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  };
  await new Promise((r) => (ws.onopen = r));
  const send = (method, params = {}) =>
    new Promise((res) => { const id = ++seq; pend.set(id, res); ws.send(JSON.stringify({ id, method, params })); });

  await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride", {
    width: +w, height: +h, deviceScaleFactor: 1, mobile: +w < 768,
  });
  const url = /^(https?|file):/.test(route) ? route : BASE + "/" + route;
  await send("Page.navigate", { url });
  await sleep(3500);

  const probe = await send("Runtime.evaluate", {
    expression: `JSON.stringify({cw:document.documentElement.clientWidth,sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight})`,
    returnByValue: true,
  });
  const m = JSON.parse(probe.result.result.value);
  const shot = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  const buf = Buffer.from(shot.result.data, "base64");
  const abs = resolve(out);
  mkdirSync(dirname(abs), { recursive: true });
  writeFileSync(abs, buf);
  console.log(JSON.stringify({ file: abs, bytes: buf.length, clientWidth: m.cw, scrollWidth: m.sw, scrollHeight: m.sh, overflowX: m.sw > m.cw }));
  ws.close();
} finally {
  proc.kill();
}
