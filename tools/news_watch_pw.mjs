// 资讯采集的浏览器侧车：用 Playwright 渲染各媒体的搜索结果页，抽出「标题 / 链接 / 日期线索」。
// 只做抽取，不做任何业务判断（过滤、归字段、入库都在 news_watch.py）。
// 用法：node news_watch_pw.mjs <targets.json> <out.json>
//   targets: [{source, company, keyword, url}]
//   out:     [{source, company, keyword, url, status, items:[{title, href, ctx}], note}]
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

// playwright 装在 DSH 的 web profile 里，不在本仓库；按顺序找，找不到就明确报错而不是静默空跑
const CANDIDATES = [
  process.env.NEWS_PW_DIR,
  `${process.env.HOME}/.dsh/profiles/web`,
  `${process.env.HOME}/.npm-global/lib/node_modules/rea-agents`,
].filter(Boolean);
let chromium = null;
for (const dir of CANDIDATES) {
  try {
    const req = createRequire(path.join(dir, "noop.js"));
    ({ chromium } = req("playwright"));
    break;
  } catch (_) { /* 试下一个 */ }
}
if (!chromium) {
  console.error("找不到 playwright 模块；已尝试：" + CANDIDATES.join(", ") + "。可用 NEWS_PW_DIR 指定。");
  process.exit(3);
}

const [, , targetsPath, outPath] = process.argv;
const targets = JSON.parse(fs.readFileSync(targetsPath, "utf8"));
const RATE = Number(process.env.NEWS_RATE_MS || 3000);

const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const ctx = await browser.newContext({ locale: "zh-CN", viewport: { width: 1440, height: 900 } });
const results = [];

for (const t of targets) {
  const page = await ctx.newPage();
  const rec = { ...t, status: "ok", items: [], note: "" };
  try {
    await page.goto(t.url, { waitUntil: "domcontentloaded", timeout: 45000 });
    await page.waitForTimeout(5500);
    for (let i = 0; i < 2; i++) { await page.mouse.wheel(0, 1600); await page.waitForTimeout(700); }
    const kw = t.keyword.split(/\s+/)[0];
    const bodyLen = await page.evaluate(() => document.body.innerText.length);
    if (bodyLen < 300) { rec.status = "empty_page"; rec.note = `正文仅 ${bodyLen} 字，疑似被拦或未渲染`; }
    rec.items = await page.evaluate((kw) => {
      const seen = new Set(), out = [];
      for (const a of document.querySelectorAll("a[href]")) {
        const title = (a.innerText || "").trim().replace(/\s+/g, " ");
        if (title.length < 8 || title.length > 100) continue;
        if (!title.includes(kw)) continue;
        const href = a.href;
        if (!/^https?:/.test(href) || seen.has(href)) continue;
        seen.add(href);
        // 上下文必须只属于这一条：从链接向上找，直到祖先里「含目标关键词的链接」不止一个就停在上一层。
        // 否则父容器是整个列表时，所有条目会共享列表里第一个日期（第一财经实测踩过）。
        let box = a, shared = false;
        while (box.parentElement && box.parentElement !== document.body) {
          const up = box.parentElement;
          let n = 0;
          for (const x of up.querySelectorAll("a[href]")) {
            if ((x.innerText || "").includes(kw) && (x.innerText || "").trim().length >= 8) n++;
          }
          if (n > 1 && up !== box) { shared = n > 1 && box === a; break; }
          box = up;
          if ((box.innerText || "").length > 400) break;
        }
        out.push({ title, href, shared, ctx: (box ? box.innerText : "").replace(/\s+/g, " ").slice(0, 200) });
        if (out.length >= 30) break;
      }
      return out;
    }, kw);
  } catch (e) {
    rec.status = "error"; rec.note = String(e).slice(0, 120);
  }
  await page.close();
  results.push(rec);
  await new Promise((r) => setTimeout(r, RATE));
}
await browser.close();
fs.writeFileSync(outPath, JSON.stringify(results, null, 1));
console.log(`[pw] 完成 ${results.length} 个页面 → ${outPath}`);
