// Playwright 侧车：用自带 Chromium（管道连接）批量打开检索页，避免 Chrome 的远程调试授权弹窗。
// 用法：node browser_check_pw.mjs <targets.json> <results.json> <sample> <waitSec> <headed:0|1>
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

// playwright 装在 DSH 的 web profile 里，不在本仓库；按顺序找，找不到就明确报错（同 news_watch_pw.mjs）
const CANDIDATES = [
  process.env.NEWS_PW_DIR,
  `${process.env.HOME}/.dsh/profiles/web`,
  `${process.env.HOME}/.npm-global/lib/node_modules/rea-agents`,
].filter(Boolean);
let chromium = null;
for (const dir of CANDIDATES) {
  try {
    ({ chromium } = createRequire(path.join(dir, "noop.js"))("playwright"));
    break;
  } catch (_) { /* 试下一个 */ }
}
if (!chromium) {
  console.error("找不到 playwright 模块；已尝试：" + CANDIDATES.join(", ") + "。可用 NEWS_PW_DIR 指定。");
  process.exit(3);
}

const [, , targetsPath, resultsPath, sample, waitSec, headed] = process.argv;
const targets = JSON.parse(fs.readFileSync(targetsPath, "utf8"));
const profile = process.env.WA_PW_PROFILE || `${process.env.HOME}/.cache/wa-pw-profile`;

const options = {
  headless: headed !== "1",
  locale: "zh-CN",
  viewport: { width: 1440, height: 900 },
  args: ["--disable-blink-features=AutomationControlled"],
};
// 优先用系统 Chrome（channel），避免 Playwright 自带 Chromium 版本缺失；
// 通过 Playwright 的管道启动，不会触发 Chrome 的远程调试授权弹窗。
let context;
try {
  context = await chromium.launchPersistentContext(profile, { ...options, channel: "chrome" });
} catch (err) {
  console.warn(`[pw] 系统 Chrome 启动失败，回退自带 Chromium：${String(err).slice(0, 120)}`);
  context = await chromium.launchPersistentContext(profile, options);
}

const results = [];
for (const target of targets) {
  const page = await context.newPage();
  try {
    await page.goto(target.url, { waitUntil: "domcontentloaded", timeout: 45000 });
    await page.waitForTimeout(Number(waitSec) * 1000);
    const info = await page.evaluate((s) => {
      const text = (document.body.innerText || "").replace(/\s+/g, " ");
      return {
        title: document.title.slice(0, 90),
        url: location.href.slice(0, 150),
        len: text.length,
        has: (document.title + text).indexOf(s) >= 0,
        snippet: text.slice(0, 300),
      };
    }, sample);
    results.push({ id: target.id, ...info });
  } catch (err) {
    results.push({ id: target.id, error: String(err).slice(0, 200), len: 0 });
  } finally {
    await page.close().catch(() => {});
  }
}

await context.close();
fs.writeFileSync(resultsPath, JSON.stringify(results, null, 2));
console.log(`[pw] ${results.length} 条完成，profile: ${profile}`);
