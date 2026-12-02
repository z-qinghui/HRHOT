#!/usr/bin/env python3
"""企查查数据接入（采集管道主路径；仅标准库 + PyYAML）。

定位
    采集管道：本脚本 → qcc-agent-cli（--json）→ 原始 JSON 落盘 → 抽字段 → 情报卡/情报库
    探索层　：企查查 MCP（按服务拆分端点），只在 AI 会话里按需调用，见 `qcc.py mcp`

凭证
    只从 config/.env 读取；进程内不打印、不进命令行参数（避免 ps / history 泄漏）。
    `qcc` 自身读 ~/.qcc/config.json，本脚本按 600 权限把 .env 同步过去。

子命令
    check                     校验 .env / CLI / 连接性
    sync                      把 .env 同步进 ~/.qcc/config.json
    tools [--server S]        导出工具清单到 process/qcc/_tools/tools.json
    list [--server S]         列出服务与工具名（读本地缓存，不联网）
    map [--apply] [--write]   用 hint 关键词把映射表里 tool 为空的条目自动补全
    probe   --company C --server S --tool T [--param k=v]   打印 JSON 结构，辅助填 path
    raw     --company C --server S --tool T [--param k=v]   只取原始 JSON 落盘
    collect --company C [--fields a,b] [--all] [--write-card 卡] [--dry-run]
    mcp [--format json|dsh|text]                            输出 MCP 配置
    selftest                                                离线自测（不联网）
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from urllib.parse import urlencode

try:
    import yaml
except ImportError:
    sys.exit("缺少 PyYAML：pip3 install pyyaml")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
CONFIG = os.path.join(ROOT, "config")
OUTPUT = os.path.join(ROOT, "output")            # 最终产出：情报卡、情报库
PROCESS = os.path.join(ROOT, "process")          # 过程数据：原始响应、日志、运行态
ENV_FILE = os.path.join(CONFIG, ".env")
MAPPING = os.path.join(ROOT, "config", "企查查工具映射.yaml")
QCC_OUT = os.path.join(PROCESS, "qcc")
TOOLS_OUT = os.path.join(QCC_OUT, "_tools")
CLI_CONFIG = os.path.join(os.path.expanduser("~"), ".qcc", "config.json")
CLI_TOOLS_CACHE = os.path.join(os.path.expanduser("~"), ".qcc", "cache", "tools.json")
DEFAULT_BASE = "https://agent.qcc.com/mcp"
MCP_SERVERS = ["company", "risk", "operation", "ipr", "executive"]

BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=\-]{6,}")
KEY_RE = re.compile(r"(?i)(api[_-]?key\s*[=:]\s*)\S+")


def redact(text):
    """抹掉任何可能出现在 CLI 输出里的凭证。"""
    if not text:
        return ""
    text = BEARER_RE.sub(r"\1***", text)
    return KEY_RE.sub(r"\1***", text)


def load_env(path=ENV_FILE):
    """解析 KEY=VALUE；不展开、不打印、不导出到全局环境。"""
    env = {}
    if not os.path.exists(path):
        return env
    with io.open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def require_key(env):
    key = env.get("QCC_API_KEY") or ""
    if not key:
        sys.exit("config/.env 缺少 QCC_API_KEY：先 cp config/.env.example config/.env 并填入密钥")
    return key


def ensure_dir(path):
    if not os.path.isdir(path):
        os.makedirs(path)


def now_stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


# --------------------------------------------------------------------------- CLI

def cli_binary(env):
    """按 QCC_CLI → PATH → 常见 npm 全局目录 顺序找可执行文件。"""
    binary = env.get("QCC_CLI") or "qcc"
    if os.path.exists(binary):
        return binary
    found = shutil.which(binary)
    if found:
        return found
    for folder in ("~/.npm-global/bin", "~/.local/bin", "/usr/local/bin", "/opt/homebrew/bin"):
        candidate = os.path.join(os.path.expanduser(folder), "qcc")
        if os.path.exists(candidate):
            return candidate
    sys.exit("找不到企查查 CLI「%s」：npm install -g qcc-agent-cli" % binary)
    return found


def run_cli(env, args, timeout=None):
    binary = cli_binary(env)
    ms = int(env.get("QCC_TIMEOUT_MS") or 60000)
    limit = timeout or (ms / 1000.0 + 15)
    try:
        proc = subprocess.run([binary] + args, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=limit)
    except subprocess.TimeoutExpired:
        return 124, "", "调用超时（%ss）：qcc %s" % (int(limit), " ".join(args[:2]))
    return (proc.returncode,
            redact(proc.stdout.decode("utf-8", "replace")),
            redact(proc.stderr.decode("utf-8", "replace")))


def write_cli_config(env):
    """把 .env 写入 qcc 读取的配置文件；不把密钥放到命令行参数上。"""
    key = require_key(env)
    base = (env.get("QCC_MCP_BASE") or DEFAULT_BASE).rstrip("/")
    cfg = {
        "version": "2.1",
        "mcp": {
            "enabled": True,
            "baseUrl": base,
            "authorization": "Bearer " + key,
            "timeout": int(env.get("QCC_TIMEOUT_MS") or 60000),
        },
    }
    ensure_dir(os.path.dirname(CLI_CONFIG))
    try:
        os.chmod(os.path.dirname(CLI_CONFIG), 0o700)
    except OSError:
        pass
    with io.open(CLI_CONFIG, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    try:
        os.chmod(CLI_CONFIG, 0o600)
    except OSError:
        pass
    return base


def pick_json(text):
    text = (text or "").strip()
    if not text:
        raise ValueError("空输出")
    try:
        return json.loads(text)
    except ValueError:
        start = min([i for i in (text.find("{"), text.find("[")) if i >= 0] or [-1])
        if start < 0:
            raise
        return json.JSONDecoder().raw_decode(text[start:])[0]


def call_tool(env, server, tool, params):
    argv = [server, tool, "--json"]
    for key in sorted(params or {}):
        value = params[key]
        if value is None or value == "":
            continue
        argv += ["--" + key, str(value)]
    rc, out, err = run_cli(env, argv)
    if rc != 0:
        detail = (err or out or "").strip()[:600]
        raise RuntimeError("qcc %s/%s 失败（退出码 %s）：%s" % (server, tool, rc, detail))
    return pick_json(out)


def load_tools_cache(refresh=False, env=None):
    if refresh or not os.path.exists(CLI_TOOLS_CACHE):
        env = env or load_env()
        rc, out, err = run_cli(env, ["update"])
        if rc != 0:
            raise RuntimeError("qcc update 失败（退出码 %s）：%s" % (rc, (err or out)[:400]))
    if not os.path.exists(CLI_TOOLS_CACHE):
        raise RuntimeError("未生成工具缓存：%s" % CLI_TOOLS_CACHE)
    with io.open(CLI_TOOLS_CACHE, encoding="utf-8") as fh:
        return json.load(fh)


def tools_of(cache, server=None):
    """展平成 [(server, tool_dict)]；兼容 {data:{server:{tools}}} 与裸 {server:{tools}} 两种缓存形状。"""
    if isinstance(cache, dict) and isinstance(cache.get("data"), dict):
        cache = cache["data"]
    rows = []
    for name, block in (cache or {}).items():
        if server and name != server:
            continue
        if not isinstance(block, dict):
            continue
        for tool in (block or {}).get("tools") or []:
            rows.append((name, tool))
    return rows


# ------------------------------------------------------------------------- 抽取

def split_path(path):
    """'data.Result[0].Name' → ['data', 'Result', 0, 'Name']"""
    parts = []
    for chunk in path.split("."):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = re.match(r"^([^\[\]]*)((?:\[\d+\])*)$", chunk)
        if not m:
            parts.append(chunk)
            continue
        if m.group(1):
            parts.append(m.group(1))
        for idx in re.findall(r"\[(\d+)\]", m.group(2)):
            parts.append(int(idx))
    return parts


def extract(obj, path):
    """按 path 取值；path 里用 || 分隔多个候选，取第一个有值的。返回 (命中路径, 值)。"""
    if not path:
        return None, None
    for candidate in [p.strip() for p in path.split("||") if p.strip()]:
        cur = obj
        ok = True
        for part in split_path(candidate):
            try:
                cur = cur[part]
            except (KeyError, IndexError, TypeError):
                ok = False
                break
        if ok and cur not in (None, "", [], {}):
            return candidate, cur
    return None, None


def apply_where(item, value):
    """映射条目的 where: {键: 值} 过滤列表（如负面舆情只留 情感类型=消极）；
    过滤后为空时返回条目的 empty 文案（「查过、确实没有」本身是结论），没有 empty 则返回 None。"""
    where = item.get("where")
    if not where or not isinstance(value, list):
        return value
    kept = [x for x in value if isinstance(x, dict) and all(str(x.get(k)) == str(v) for k, v in where.items())]
    if kept:
        return kept
    return item.get("empty")


def shape_value(item, value):
    """按映射条目整理取值：rewrite 命中即替换（如「未发现记录」→ 未上市），
    format 用 dict 的值填模板（如融资记录 → 「2020-11-05｜F轮｜1.25亿美元」）。"""
    if value is None:
        return None
    for rule in item.get("rewrite") or []:
        if isinstance(value, str) and rule.get("match") and rule["match"] in value:
            value = rule.get("to", value)
    fmt = item.get("format")
    if fmt and isinstance(value, dict):
        try:
            value = fmt.format(**value)
        except (KeyError, IndexError, ValueError):
            pass
    return value


def render_value(value):
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        flat = []
        for item in value[:6]:
            if isinstance(item, dict):
                flat.append(" / ".join("%s" % v for v in list(item.values())[:3] if v not in (None, "")))
            else:
                flat.append(str(item))
        text = "；".join(x for x in flat if x)
        return text + ("（共 %d 项）" % len(value) if len(value) > 6 else "")
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)[:200]
    return str(value)


def parse_params(pairs):
    """['k=v', 'a=b=c'] → {'k': 'v', 'a': 'b=c'}"""
    out = {}
    for pair in pairs or []:
        if "=" not in pair:
            sys.exit("--param 需要 k=v 形式，收到：%r" % pair)
        key, value = pair.split("=", 1)
        out[key.strip()] = value
    return out


def shape(obj, prefix="", depth=0, max_depth=3, out=None):
    """打印结构骨架：路径 + 标量示例，用来人工确认 path。"""
    out = out if out is not None else []
    if depth > max_depth:
        return out
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = "%s.%s" % (prefix, key) if prefix else str(key)
            if isinstance(value, (dict, list)):
                out.append((path, "(%s, %d 项)" % (type(value).__name__, len(value))))
                shape(value, path, depth + 1, max_depth, out)
            else:
                out.append((path, render_value(value)[:80]))
    elif isinstance(obj, list):
        if obj:
            shape(obj[0], "%s[0]" % prefix if prefix else "[0]", depth + 1, max_depth, out)
    return out


# ------------------------------------------------------------------------- 映射

def load_mapping(path=None):
    path = path or MAPPING
    if not os.path.exists(path):
        sys.exit("缺少映射表：%s" % os.path.relpath(path, ROOT))
    with io.open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def save_mapping(doc, path=MAPPING):
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write("# 企查查字段映射表（工具名与取值路径由 qcc.py map / probe 生成，人工可改）\n")
        yaml.safe_dump(doc, fh, allow_unicode=True, sort_keys=False,
                       default_flow_style=False, width=120)


def score_tool(tool, hints):
    text = (tool.get("name") or "").lower() + " " + (tool.get("description") or "").lower()
    return sum(1 for hint in hints if hint.lower() in text)


def mapping_entries(doc, only_fields=None):
    rows = []
    for item in doc.get("fields") or []:
        if only_fields and item.get("field") not in only_fields:
            continue
        rows.append(item)
    return rows


# ------------------------------------------------------------------------ 卡片

def card_field_index(card_path):
    """从卡片正文解析 {字段中文名: 字段ID}。"""
    index = {}
    if not os.path.exists(card_path):
        return index
    with io.open(card_path, encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"^####\s+`([\w-]+)`\s+(\S+)", line.strip())
            if m:
                index[m.group(2)] = m.group(1)
    return index


def run_card(args):
    card_py = os.path.join(HERE, "card.py")
    proc = subprocess.run([sys.executable, card_py] + args,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return (proc.returncode,
            proc.stdout.decode("utf-8", "replace"),
            proc.stderr.decode("utf-8", "replace"))


def api_source_url(env, server, tool, params):
    """来源引用用的可复现 URL：接口（server）+ 工具名 + 实际查询词，而不是 qcc.com 首页。
    例：https://agent.qcc.com/mcp/company?tool=get_company_registration_info&searchKey=北京容联易通信息技术有限公司"""
    base = (env.get("QCC_MCP_BASE") or DEFAULT_BASE).rstrip("/")
    query = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    q = urlencode({"tool": tool, **query})
    return "%s/%s?%s" % (base, server, q)


def register_source(card_path, url, label=""):
    """按「接口 + 查询词」登记来源；同一 URL 复用编号，避免每跑一次多出一行 [S#]。"""
    if os.path.exists(card_path):
        with io.open(card_path, encoding="utf-8") as fh:
            for line in fh:
                if not re.match(r"^\|\s*\[S\d+\]\s*\|", line):
                    continue
                c = [x.strip() for x in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
                # 新格式 6 列：信源在第 3 列、URL 在第 5 列；旧格式 5 列：信源第 2、URL 第 3
                if (len(c) >= 6 and c[2] == "qcc" and c[4] == url) or \
                        (len(c) == 5 and c[1] == "qcc" and c[2] == url):
                    return c[0].strip("[]")
    rc, out, err = run_card(["src", card_path, "--id", "qcc", "--url", url,
                             "--excerpt", label or url])
    m = re.search(r"\[(S\d+)\]", out or "")
    if rc != 0 or not m:
        raise RuntimeError("登记来源失败：%s" % (err or out)[:300])
    return m.group(1)


# --------------------------------------------------------------------- 子命令

def cmd_check(args):
    env = load_env()
    print("== 配置 ==")
    if not os.path.exists(ENV_FILE):
        print("  ✗ config/.env 不存在（cp config/.env.example config/.env）")
        return 1
    key = env.get("QCC_API_KEY") or ""
    print("  %s config/.env QCC_API_KEY %s" % ("✓" if key else "✗",
                                              "已配置（%d 字符）" % len(key) if key else "为空"))
    mode = oct(os.stat(ENV_FILE).st_mode & 0o777)
    print("  %s 权限 %s%s" % ("✓" if mode == "0o600" else "!", mode,
                              "" if mode == "0o600" else "（建议 chmod 600）"))
    if not key:
        return 1
    print("\n== CLI ==")
    rc, out, err = run_cli(env, ["--version"])
    print("  %s qcc --version → %s" % ("✓" if rc == 0 else "✗", (out or err).strip()[:60]))
    if rc != 0:
        return 1
    base = write_cli_config(env)
    print("  ✓ ~/.qcc/config.json 已同步（600），baseUrl=%s" % base)
    print("\n== 连接性 ==")
    try:
        cache = load_tools_cache(refresh=True, env=env)
    except RuntimeError as exc:
        print("  ✗ %s" % exc)
        return 1
    rows = tools_of(cache)
    print("  ✓ 工具清单 %d 个：%s" % (len(rows), ", ".join(
        "%s=%d" % (srv, len([1 for s, _ in rows if s == srv])) for srv in MCP_SERVERS)))
    return 0


def cmd_sync(args):
    env = load_env()
    base = write_cli_config(env)
    print("已同步 config/.env → %s（600）" % CLI_CONFIG)
    print("baseUrl=%s；authorization=Bearer ***" % base)
    return 0


def cmd_tools(args):
    env = load_env()
    cache = load_tools_cache(refresh=args.refresh, env=env)
    ensure_dir(TOOLS_OUT)
    target = os.path.join(TOOLS_OUT, "tools.json")
    with io.open(target, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=2)
    rows = tools_of(cache, args.server)
    print("工具清单 %d 个 → %s" % (len(rows), os.path.relpath(target, ROOT)))
    for srv in sorted({s for s, _ in rows}):
        print("  %-10s %d 个" % (srv, len([1 for s, _ in rows if s == srv])))
    if args.verbose:
        for srv, tool in rows:
            print("  %s/%s — %s" % (srv, tool.get("name"), (tool.get("description") or "")[:70]))
    return 0


def cmd_list(args):
    cache = load_tools_cache()
    rows = tools_of(cache, args.server)
    if not rows:
        print("无匹配工具（先 python3 tools/qcc.py tools --refresh）")
        return 1
    for srv, tool in rows:
        params = (tool.get("inputSchema") or {}).get("properties") or {}
        req = (tool.get("inputSchema") or {}).get("required") or []
        sig = ", ".join("%s%s" % ("*" if p in req else "", p) for p in params)
        print("%s/%s(%s)" % (srv, tool.get("name"), sig))
        print("    %s" % (tool.get("description") or "").strip()[:120])
    return 0


def cmd_map(args):
    doc = load_mapping()
    try:
        cache = load_tools_cache()
    except RuntimeError as exc:
        print("读取工具缓存失败：%s" % exc)
        print("先执行：python3 tools/qcc.py check")
        return 1
    changed, unresolved = 0, []
    for item in doc.get("fields") or []:
        if item.get("tool"):
            continue
        hints = item.get("hint") or []
        candidates = [t for t in tools_of(cache, item.get("server"))]
        scored = sorted(((score_tool(t, hints), t.get("name")) for _, t in candidates),
                        reverse=True)
        if not scored or scored[0][0] == 0:
            unresolved.append(item.get("field"))
            continue
        best_score, best_tool = scored[0]
        item["tool"] = best_tool
        changed += 1
        print("%-18s → %s/%s（命中 %d 个关键词）" % (
            item.get("field"), item.get("server"), best_tool, best_score))
        runner_up = [name for score, name in scored[1:4] if score == best_score]
        if runner_up:
            print("    同分候选：%s（可用 --field 手工指定）" % ", ".join(runner_up))
    print("\n补全 %d 条；未匹配 %d 条%s" % (
        changed, len(unresolved), ("：" + "、".join(unresolved[:8])) if unresolved else ""))
    if args.write and changed:
        save_mapping(doc)
        print("已写回 %s" % os.path.relpath(MAPPING, ROOT))
    elif changed:
        print("（加 --write 写回映射表）")
    return 0


def cmd_probe(args):
    env = load_env()
    params = parse_params(args.param)
    data = call_tool(env, args.server, args.tool, params)
    ensure_dir(os.path.join(QCC_OUT, args.company))
    path = os.path.join(QCC_OUT, args.company, "%s__%s.json" % (args.server, args.tool))
    with io.open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    print("原始响应 → %s" % os.path.relpath(path, ROOT))
    print("\n结构骨架（顶层 3 层，填 mapping 的 path 用）：")
    for key, value in shape(data):
        print("  %-46s %s" % (key, value))
    return 0


def cmd_raw(args):
    env = load_env()
    params = parse_params(args.param)
    data = call_tool(env, args.server, args.tool, params)
    folder = os.path.join(QCC_OUT, args.company)
    ensure_dir(folder)
    path = os.path.join(folder, "%s__%s.json" % (args.server, args.tool))
    with io.open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    print("已落盘 %s（%d 字节）" % (os.path.relpath(path, ROOT),
                                   os.path.getsize(path)))
    return 0


def cmd_collect(args):
    env = load_env()
    doc = load_mapping()
    only = {x.strip() for x in args.fields.split(",") if x.strip()} if args.fields else None
    entries = mapping_entries(doc, only)
    if not entries:
        print("映射表没有可用条目")
        return 1
    pending = [e for e in entries if not e.get("tool")]
    if pending and not args.only_mapped:
        print("有 %d 条映射尚未分配工具（%s）；先跑 qcc.py map --write，或加 --only-mapped 跳过" % (
            len(pending), "、".join(str(e.get("field")) for e in pending[:5])))
        return 1
    entries = [e for e in entries if e.get("tool")]
    if not entries:
        print("过滤后没有可采集条目：先跑 python3 tools/qcc.py map --write 补全工具名，"
              "或用 probe 确认 path 后重试")
        return 1

    folder = os.path.join(QCC_OUT, args.company)
    ensure_dir(folder)
    results, used = [], {}
    for item in entries:
        server, tool = item.get("server"), item.get("tool")
        params = {}
        for key, value in (item.get("params") or {}).items():
            params[key] = str(value).replace("{企业名称}", args.company)
        cache_key = (server, tool, json.dumps(params, sort_keys=True))
        raw_path = os.path.join(folder, "%s__%s.json" % (server, tool))
        if cache_key not in used:
            if os.path.exists(raw_path) and (args.reuse or args.offline):
                with io.open(raw_path, encoding="utf-8") as fh:
                    used[cache_key] = json.load(fh)
            elif args.offline:
                used[cache_key] = None
            else:
                try:
                    used[cache_key] = call_tool(env, server, tool, params)
                except Exception as exc:                 # noqa: BLE001 - 单条失败不拖垮整批
                    used[cache_key] = exc
                else:
                    with io.open(raw_path, "w", encoding="utf-8") as fh:
                        json.dump(used[cache_key], fh, ensure_ascii=False, indent=2)
        data = used[cache_key]
        url = api_source_url(env, server, tool, params)
        if data is None:
            results.append({"field": item.get("field"), "value": "", "path": "",
                            "status": "跳过", "note": "离线模式：无缓存",
                            "api": "%s/%s" % (server, tool), "url": url})
            continue
        if isinstance(data, Exception):
            results.append({"field": item.get("field"), "value": "", "path": "",
                            "status": "失败", "note": str(data)[:160],
                            "api": "%s/%s" % (server, tool), "url": url})
            continue
        hit_path, value = extract(data, item.get("path"))
        value = shape_value(item, apply_where(item, value))
        results.append({
            "field": item.get("field"),
            "value": render_value(value) if value is not None else "",
            "path": hit_path or "",
            "status": "命中" if value is not None else "未命中",
            "note": item.get("note") or "",
            "conf": item.get("conf", 4),
            "api": "%s/%s" % (server, tool),
            "url": url,
        })

    report = os.path.join(folder, "采集结果.md")
    lines = ["# 企查查采集结果 · %s" % args.company, "",
             "- 采集时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "- 来源：企查查（qcc-agent-cli，置信度基准 4）",
             "- 命中 %d / %d" % (len([r for r in results if r["status"] == "命中"]), len(results)),
             "", "| 字段 | 值 | 状态 | 接口 | 取值路径 |", "| --- | --- | :-: | --- | --- |"]
    for row in results:
        value = (row["value"] or "").replace("|", r"\|")
        lines.append("| %s | %s | %s | `%s` | %s |" % (
            row["field"], value or "—", row["status"], row["api"], row["path"] or "—"))
    with io.open(report, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join("%-18s %-6s %s" % (r["field"], r["status"], (r["value"] or "—")[:60])
                    for r in results))
    print("\n报告 → %s" % os.path.relpath(report, ROOT))

    if args.write_card:
        card = args.write_card
        import fieldmap
        index = fieldmap.card_index(card)
        written, srcs = 0, []
        # 字段合并后多条映射可能落到同一卡片字段：先按字段 ID 合并成一个值，避免后写覆盖先写
        merged, missing = fieldmap.merge_rows([r for r in results if r["status"] == "命中"], index)
        for name in missing:
            print("跳过（卡片无此字段）：%s" % name)
        for row in merged:
            fid = row["fid"]
            with io.open(card, encoding="utf-8") as fh:
                ok_, why = fieldmap.may_write(fh.read(), fid, "qcc")
            if not ok_:
                print("保留现值 %s %s：%s" % (fid, row["field"], why))
                continue
            # 来源登记到「接口 + 查询词」粒度；合并字段登记全部参与接口
            mine = []
            for part in row["parts"]:
                s_ = register_source(card, part["url"], "%s %s" % (part["api"], part["field"]))
                if s_ not in mine:
                    mine.append(s_)
            srcs += mine
            src = ",".join(mine)
            rc, out, err = run_card(["set", card, fid, "--value", row["value"],
                                     "--src", src, "--conf", str(row["conf"]),
                                     "--status", "已验证"])
            if rc != 0:
                print("写卡失败 %s：%s" % (row["field"], (err or out)[:200]))
                continue
            written += 1
        rc, out, err = run_card(["sync", card])
        uniq = sorted(set(srcs), key=lambda s: int(s[1:]))
        print("写卡 %d 个字段（来源 %s）→ %s；sync：%s" % (
            written, "、".join("[%s]" % s for s in uniq) or "无", card,
            "ok" if rc == 0 else (err or out)[:200]))
    elif args.dry_run:
        print("--dry-run：不写卡")
    return 0


def cmd_mcp(args):
    base = (load_env().get("QCC_MCP_BASE") or DEFAULT_BASE).rstrip("/")
    servers = [args.server] if args.server else MCP_SERVERS
    if args.format == "json":
        cfg = {}
        for srv in servers:
            cfg["qcc-" + srv] = {
                "url": "%s/%s/stream" % (base, srv),
                "headers": {"Authorization": "Bearer <QCC_API_KEY>"},
            }
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
    elif args.format == "dsh":
        lines = ["- insert:"]
        for srv in servers:
            lines += [
                "    - id: qcc-%s" % srv,
                '      name: "@deepseek-ai/dsh-mcp-client"',
                "      config:",
                "        serverName: qcc-%s" % srv,
                "        transport: streamable-http",
                "        url: %s/%s/stream" % (base, srv),
                "        headers:",
                "          Authorization: !!js '`Bearer ${process.env.QCC_API_KEY}`'",
            ]
        print("\n".join(lines))
    else:
        print("采集管道（默认走 CLI，零 MCP 上下文开销）：")
        print("  python3 tools/qcc.py collect --company <企业全称>")
        print("\n探索层 MCP，共 %d 个端点：%s" % (len(servers), base))
        for srv in servers:
            print("  qcc-%-9s %s/%s/stream" % (srv, base, srv))
        print("\n输出给其他 AI 工具（Cursor/Trae/OpenClaw）：qcc.py mcp --format json")
        print("输出 DSH 补丁（按需 --patch 加载）：qcc.py mcp --format dsh")
        print("\n注意：5 个服务合计约 150 个工具 schema，常驻会显著抬高每轮上下文，"
              "只在需要探索时加载。")
    return 0


def cmd_selftest(args):
    ok = True

    def check(label, got, want):
        nonlocal ok
        good = got == want
        ok = ok and good
        print("  %s %s → %r" % ("✓" if good else "✗", label, got))

    payload = {"code": 200, "data": {"Result": [{"Name": "北京容联易通信息技术有限公司",
                                                 "StartDate": "2009-01-01"}]},
               "list": [{"a": 1}, {"a": 2}]}
    print("== extract ==")
    check("点号路径", extract(payload, "data.Result[0].Name")[1], "北京容联易通信息技术有限公司")
    check("候选路径回退", extract(payload, "data.Missing || data.Result[0].StartDate")[1], "2009-01-01")
    check("数组索引", extract(payload, "list[1].a")[1], 2)
    check("未命中", extract(payload, "nope.deep")[1], None)
    print("== redact ==")
    check("Bearer 脱敏", redact("Authorization: Bearer abcdef123456"), "Authorization: Bearer ***")
    check("空值安全", redact(None), "")
    print("== 映射表 ==")
    try:
        doc = load_mapping()
        fields = doc.get("fields") or []
        check("字段条目数 > 0", len(fields) > 0, True)
        check("每条有 server", all(f.get("server") for f in fields), True)
    except SystemExit:
        print("  ✗ 映射表缺失")
        ok = False
    print("== 卡片字段索引 ==")
    card = os.path.join(OUTPUT, "情报卡", "容联.md")
    index = card_field_index(card)
    print("  %s 解析到 %d 个字段名（卡片不存在时为 0 属正常）" % (
        "✓" if index else "-", len(index)))
    print("\n%s" % ("全部通过" if ok else "存在失败项"))
    return 0 if ok else 1


def build_parser():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    x = sub.add_parser("check", help="校验配置与连通性")
    x.set_defaults(fn=cmd_check)

    x = sub.add_parser("sync", help="同步 .env 到 ~/.qcc/config.json")
    x.set_defaults(fn=cmd_sync)

    x = sub.add_parser("tools", help="导出工具清单")
    x.add_argument("--server")
    x.add_argument("--refresh", action="store_true")
    x.add_argument("--verbose", action="store_true")
    x.set_defaults(fn=cmd_tools)

    x = sub.add_parser("list", help="列出工具（读缓存）")
    x.add_argument("--server")
    x.set_defaults(fn=cmd_list)

    x = sub.add_parser("map", help="按 hint 自动补全工具名")
    x.add_argument("--apply", action="store_true", help="（默认即执行匹配）")
    x.add_argument("--write", action="store_true", help="写回映射表")
    x.set_defaults(fn=cmd_map)

    for name, fn, hlp in (("probe", cmd_probe, "打印 JSON 结构"), ("raw", cmd_raw, "原始 JSON 落盘")):
        x = sub.add_parser(name, help=hlp)
        x.add_argument("--company", required=True)
        x.add_argument("--server", required=True)
        x.add_argument("--tool", required=True)
        x.add_argument("--param", action="append", help="k=v，可重复")
        x.set_defaults(fn=fn)

    x = sub.add_parser("collect", help="按映射采集并抽字段")
    x.add_argument("--company", required=True)
    x.add_argument("--fields", help="只采这些字段，逗号分隔")
    x.add_argument("--only-mapped", action="store_true")
    x.add_argument("--reuse", action="store_true", help="复用 process/qcc/<企业>/ 已落盘的原始 JSON，不重复调用接口")
    x.add_argument("--offline", action="store_true", help="仅用已缓存 JSON：缺工具的字段跳过，绝不联网（配合 --write-card 离线落卡）")
    x.add_argument("--write-card", help="写入指定情报卡")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(fn=cmd_collect)

    x = sub.add_parser("mcp", help="输出 MCP 配置")
    x.add_argument("--format", choices=["json", "dsh", "text"], default="text")
    x.add_argument("--server", choices=MCP_SERVERS)
    x.set_defaults(fn=cmd_mcp)

    x = sub.add_parser("selftest", help="离线自测")
    x.set_defaults(fn=cmd_selftest)
    return p


def main():
    args = build_parser().parse_args()
    try:
        return args.fn(args)
    except RuntimeError as exc:                      # 网络/凭证/CLI 层的可预期失败
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
