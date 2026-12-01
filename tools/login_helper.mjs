// 打开登录窗口：供人工登录 3 个登录墙信源，登录态写入 Playwright 持久 profile。
// 完成后由外部创建标记文件 /tmp/wa-login-done（或等待 15 分钟超时），脚本关闭窗口并保存登录态。
import fs from "node:fs";
import { chromium } from "playwright";

const profile = process.env.WA_PW_PROFILE || `${process.env.HOME}/.cache/wa-pw-profile`;
const marker = process.env.WA_LOGIN_DONE || "/tmp/wa-login-done";
fs.rmSync(marker, { force: true });

const pages = [
  ["爱企查", "https://aiqicha.baidu.com/"],
  ["BOSS直聘", "https://www.zhipin.com/web/user/?ka=header-login"],
  ["天眼查", "https://www.tianyancha.com/login"],
];

const context = await chromium.launchPersistentContext(profile, {
  channel: "chrome",
  headless: false,
  locale: "zh-CN",
  viewport: { width: 1440, height: 900 },
});

for (const [name, url] of pages) {
  const page = await context.newPage();
  let status = "-";
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      const resp = await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60000 });
      status = resp ? resp.status() : "-";
    } catch (err) {
      console.log(`[login] ${name} 第 ${attempt} 次打开失败：${String(err).slice(0, 100)}`);
    }
    await page.waitForTimeout(2500);
    if (!page.url().startsWith("about:blank")) break;
  }
  await page.waitForTimeout(1500);
  const title = await page.title().catch(() => "");
  console.log(`[login] ${name} | ${page.url().slice(0, 80)} | ${title.slice(0, 40)} | HTTP ${status}`);
  await page.bringToFront().catch(() => {});
  await new Promise((r) => setTimeout(r, 1200));
}

console.log(`[login] 当前标签数：${context.pages().length}，请在窗口内完成登录。`);
const deadline = Date.now() + 15 * 60 * 1000;
while (Date.now() < deadline) {
  if (fs.existsSync(marker)) break;
  await new Promise((r) => setTimeout(r, 2000));
}
await context.close();
console.log("[login] 窗口已关闭，登录态已保存");
