// 资讯采集的浏览器侧车（web-access 版）：经 CDP Proxy（localhost:3456，用户 Chrome）渲染搜索结果页，
// 抽出「标题 / 链接 / 日期线索」。输入输出契约与 news_watch_pw.mjs 完全一致，由 news_watch.py 优先调用。
// 只做抽取，不做业务判断。只开自己的后台 tab、取完即关，不动用户的 tab。
// 用法：node news_watch_cdp.mjs <targets.json> <out.json>
import fs from "node:fs";

const PROXY = process.env.CDP_PROXY || "http://127.0.0.1:3456";
const RATE = Number(process.env.NEWS_RATE_MS || 3000);
const [, , targetsPath, outPath] = process.argv;
const targets = JSON.parse(fs.readFileSync(targetsPath, "utf8"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function call(p, body, ms = 60000) {
  const r = await fetch(PROXY + p, {
    method: body === undefined ? "GET" : "POST",
    body,
    signal: AbortSignal.timeout(ms),
  });
  const t = await r.text();
  if (!r.ok) throw new Error(`${p} → HTTP ${r.status} ${t.slice(0, 120)}`);
  return t;
}
async function evalJs(tid, js) {
  const j = JSON.parse(await call(`/eval?target=${tid}`, js, 30000));
  if (j.error) throw new Error("eval: " + String(j.error).slice(0, 100));
  return j.value;
}

// 与 news_watch_pw.mjs 同一份抽取逻辑
function extract(kw) {
  const seen = new Set(), out = [];
  for (const a of document.querySelectorAll("a[href]")) {
    const title = (a.innerText || "").trim().replace(/\s+/g, " ");
    if (title.length < 8 || title.length > 100) continue;
    if (!title.includes(kw)) continue;
    const href = a.href;
    if (!/^https?:/.test(href) || seen.has(href)) continue;
    seen.add(href);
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
}

const health = JSON.parse(await call("/health", undefined, 8000).catch(() => "{}"));
if (!health.connected) {
  console.error("CDP Proxy 未连接（先运行 web-access 的 check-deps.mjs）");
  process.exit(3);
}

const results = [];
for (const t of targets) {
  const rec = { ...t, status: "ok", items: [], note: "" };
  let tid = null;
  try {
    tid = JSON.parse(await call("/new", t.url, 90000)).targetId;
    await sleep(5500);
    for (let i = 0; i < 2; i++) { await evalJs(tid, "window.scrollBy(0,1600);0"); await sleep(700); }
    const kw = t.keyword.split(/\s+/)[0];
    const bodyLen = await evalJs(tid, "document.body.innerText.length");
    if (bodyLen < 300) { rec.status = "empty_page"; rec.note = `正文仅 ${bodyLen} 字，疑似被拦或未渲染`; }
    const v = await evalJs(tid, `JSON.stringify((${extract.toString()})(${JSON.stringify(kw)}))`);
    rec.items = JSON.parse(v || "[]");
  } catch (e) {
    rec.status = "error"; rec.note = String(e).slice(0, 120);
  }
  if (tid) await call(`/close?target=${tid}`, undefined, 15000).catch(() => {});
  results.push(rec);
  await sleep(RATE);
}
fs.writeFileSync(outPath, JSON.stringify(results, null, 1));
console.log(`[cdp] 完成 ${results.length} 个页面 → ${outPath}`);
