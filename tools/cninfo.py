#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""巨潮资讯（深证信数据服务平台 webapi.cninfo.com.cn）采集脚本 —— 检查 / 查接口 / 校准取值路径。

设计约束
    只从 config/.env 读取 CNINFO_* 凭证；进程内不打印、不进命令行参数（避免 ps / history 泄漏）。
    接口文档站本身免登录（apiDocTree / apiDoc/info 不需要 token），但**真实数据接口需要 access_token**，
    无 token 返回 401 未经授权的访问,code_005_ipban_notoken。

用法
    python3 tools/cninfo.py check                                  校验凭证与连通性
    python3 tools/cninfo.py apis [--grep 招聘] [--like p_com]       查接口编码（本地缓存 2081 个）
    python3 tools/cninfo.py doc --name p_job                       看某接口完整入参/输出字段
    python3 tools/cninfo.py probe --name p_job --param cid=xxx     真实调用并打印 JSON 结构骨架
    python3 tools/cninfo.py probe --name p_gsinfo_batch \
            --param fullname=北京容联易通信息技术有限公司            ★ 第一步：确认能否拿到 cid
    python3 tools/cninfo.py collect [--company 安硕技术]            批量采集（落 process/cninfo/）
    python3 tools/cninfo.py collect --company 安硕技术 \
            --reuse --write-card output/情报卡/安硕技术.md          复用缓存 JSON + 直接落卡（接口粒度来源）
    python3 tools/cninfo.py dict [--all] [--force]                 抓字段中文名（免登录文档站，不计费）
    python3 tools/cninfo.py dict --grep 律师                       反查：哪个接口的哪个键叫「律师事务所」
    python3 tools/cninfo.py dict --api p_stock2100                 看某接口的 英文键 → 中文名 对照
    python3 tools/cninfo.py zh [--company 安硕技术] [--md]          离线重渲染 中文数据.json（--md 加逐接口表格）
    python3 tools/cninfo.py card [--company 安硕技术] [--dry-run]   离线落卡：中文数据.json（中文字段名）→ 情报卡
    python3 tools/cninfo.py columns --build                        由映射表生成 config/巨潮采集列.yaml（@column 选列）
    python3 tools/cninfo.py columns                                看每接口 选列/全列，及是否支持 @column
    python3 tools/cninfo.py collect --full-columns                 临时关闭选列，取回全列
    python3 tools/cninfo.py src --api stock/p_stock2107 \
            --param scode=300380 [--card output/情报卡/安硕技术.md]  登记接口粒度的来源 URL

退出码
    0 成功 / 1 配置或网络错误 / 2 需要人看一眼（如 401 未授权、未订购该接口）
"""
from __future__ import print_function

import collections
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONFIG = os.path.join(ROOT, "config")
PROCESS = os.path.join(ROOT, "process", "cninfo")

ENV_FILE = os.path.join(CONFIG, ".env")
TREE_CACHE = os.path.join(PROCESS, "doc_tree.json")
FIELD_CACHE = os.path.join(PROCESS, "字段字典.json")
CALL_PARAMS = "_调用参数.json"
BASE = "https://webapi.cninfo.com.cn/api"
DOC_BASE = "https://webapi.cninfo.com.cn/api-cloud-gateway-manage"
UA = "Mozilla/5.0 (X11; Linux x86_64) HRHOT-cninfo/1.0"

# 实测到的失败码（2026-12-01）
_AUTH_HINT = {
    "401": "令牌缺失或无效（code_005_ipban_notoken）；或无该接口权限",
    "402": "参数校验未过（文案里的 RequestCheckFilter 是网关校验器的类名，不是参数名）：按 apiDoc 的 inputParameter 把可选参数也传全，如分页接口必须给 page + rows",
    "405": "token 已过期（有效期 2 小时）：到控制台「个人中心 → 我的凭证」重新生成，替换 config/.env 的 CNINFO_ACCESS_TOKEN",
    "415": "该用户没有购买包时长服务：此接口收费，需在控制台购买时长包后重试",
}


# ----------------------------------------------------------------- 基础设施
def redact(text):
    """抹掉可能混进输出里的凭证。"""
    text = str(text)
    token = os.environ.get("_CNINFO_TOKEN_FOR_REDACT")
    if token and len(token) > 8:
        text = text.replace(token, "***")
    return re.sub(r"(access_token=)[^&\s\"']+", r"\1***", text)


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


def http_json(url, data=None, timeout=30):
    """POST/GET 一个 JSON 接口，返回解析后的对象。错误统一抛 RuntimeError。"""
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(url, data=body)
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "application/json")
    if body is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as fh:
            raw = fh.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace") if exc.fp else ""
        raise RuntimeError("HTTP %s %s" % (exc.code, redact(raw[:300])))
    except Exception as exc:  # 网络/超时
        raise RuntimeError("请求失败：%s" % redact(exc))
    try:
        return json.loads(raw)
    except ValueError:
        raise RuntimeError("返回不是 JSON：%s" % redact(raw[:300]))


# ----------------------------------------------------------------- 接口文档
def fetch_tree(force=False):
    """拉全量接口树并缓存；返回 {接口名: {code, alias, path}}。"""
    if not force and os.path.exists(TREE_CACHE):
        with io.open(TREE_CACHE, encoding="utf-8") as fh:
            return json.load(fh)
    payload = http_json(DOC_BASE + "/apiDoc/apiDocTree", {"type": 2})
    if payload.get("code") != "000000":
        raise RuntimeError("取接口树失败：%s" % redact(payload.get("msg")))
    flat = {}

    def walk(node, trail):
        kids = node.get("children") or []
        label = node.get("alias") or node.get("name") or ""
        if not kids and node.get("code"):
            flat[node.get("name")] = {
                "code": node["code"],
                "alias": node.get("alias") or "",
                "path": node.get("requestPath") or "",
                "category": trail[-1] if trail else "",
            }
        for kid in kids:
            walk(kid, trail + ([label] if label else []))

    for root in payload.get("data") or []:
        walk(root, [])
    if not os.path.isdir(PROCESS):
        os.makedirs(PROCESS)
    with io.open(TREE_CACHE, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(flat, ensure_ascii=False, indent=1, sort_keys=True))
    return flat


def fetch_detail(code):
    """按叶子节点 code 拉接口详情。"""
    return http_json(DOC_BASE + "/apiDoc/info?gatewayCode=" + urllib.parse.quote(code), {}, 30)


def skeleton(value, depth=0, maxdepth=4):
    """把返回结构压成「键 + 类型」骨架，避免把整份数据铺到终端。"""
    pad = "  " * depth
    if depth >= maxdepth:
        return pad + "…"
    if isinstance(value, dict):
        lines = []
        for key, item in list(value.items())[:40]:
            if isinstance(item, dict):
                lines.append("%s%s: {…}" % (pad, key))
                lines.append(skeleton(item, depth + 1, maxdepth))
            elif isinstance(item, list):
                head = ("，样例 " + json.dumps(item[0], ensure_ascii=False)[:120]) if item else "空"
                lines.append("%s%s: [%d 项%s]" % (pad, key, len(item), head))
            else:
                text = str(item)
                lines.append("%s%s: %s" % (pad, key, text[:80]))
        return "\n".join(lines)
    return pad + str(value)[:120]


# ----------------------------------------------------------------- 命令
def cmd_check(argv):
    env = load_env()
    token = env.get("CNINFO_ACCESS_TOKEN", "")
    print("配置检查")
    if not os.path.exists(ENV_FILE):
        print("  ✗ config/.env 不存在（cp config/.env.example config/.env）")
        return 1
    mode = oct(os.stat(ENV_FILE).st_mode & 0o777)
    print("  %s config/.env 权限 %s%s" % ("✓" if mode == "0o600" else "!", mode,
                                          "" if mode == "0o600" else "（建议 chmod 600）"))
    for key in ("CNINFO_ACCESS_KEY", "CNINFO_ACCESS_SECRET", "CNINFO_ACCESS_TOKEN"):
        value = env.get(key, "")
        print("  %s %s %s" % ("✓" if value else "✗", key,
                              "已填（%d 字符）" % len(value) if value else "缺失"))
    if not token:
        print("\n先填 CNINFO_ACCESS_TOKEN：控制台「个人中心 → 接口认证」")
        return 1
    os.environ["_CNINFO_TOKEN_FOR_REDACT"] = token

    print("\n接口文档站（免登录）")
    try:
        flat = fetch_tree(force="--refresh" in argv)
        print("  ✓ 接口树 %d 个，缓存 %s" % (len(flat), os.path.relpath(TREE_CACHE, ROOT)))
    except RuntimeError as exc:
        print("  ✗ %s" % exc)
        return 1

    print("\n数据接口鉴权（免费接口 p_stock2100，不计费）")
    url = "%s/stock/p_stock2100?%s" % (
        BASE, urllib.parse.urlencode({"access_token": token, "scode": "300380"}))
    try:
        payload = http_json(url)
    except RuntimeError as exc:
        print("  ✗ %s" % redact(exc))
        return 2
    code = str(payload.get("resultcode"))
    if code != "200":
        print("  ✗ resultcode=%s %s" % (code, payload.get("resultmsg")))
        print("    %s" % _AUTH_HINT.get(code, "未知错误码：先在控制台确认该接口已订购"))
        return 2
    print("  ✓ token 有效（resultcode=200，样例 300380）")
    print(skeleton(payload, 1))
    print("\n收费接口（只提示，不调用）")
    print("  p_gsinfo_batch 需购买包时长：拿它验 token 会一直拿到 415，不是鉴权失败")
    print("  省钱验 token 用 p_stock2100 / p_stock2101 这类免费接口")
    return 0


def cmd_apis(argv):
    query = ""
    pattern = ""
    for idx, item in enumerate(argv):
        if item in ("--grep", "-g") and idx + 1 < len(argv):
            query = argv[idx + 1]
        if item in ("--like", "-l") and idx + 1 < len(argv):
            pattern = argv[idx + 1]
    flat = fetch_tree(force="--refresh" in argv)
    rows = []
    for name, meta in sorted(flat.items()):
        haystack = name + meta.get("alias", "") + meta.get("category", "")
        if query and query not in haystack:
            continue
        if pattern and not re.search(pattern, name):
            continue
        rows.append((name, meta))
    print("命中 %d 个（全站 %d）" % (len(rows), len(flat)))
    for name, meta in rows[:80]:
        print("  %-22s %-28s %s" % (name, meta.get("alias", "")[:26], meta.get("path", "")))
    if len(rows) > 80:
        print("  … 还有 %d 个，缩小 --grep" % (len(rows) - 80))
    return 0


def cmd_doc(argv):
    name = _arg(argv, "--name", "-n")
    if not name:
        print("用法：python3 tools/cninfo.py doc --name p_job")
        return 1
    flat = fetch_tree()
    meta = flat.get(name)
    if not meta:
        print("接口名 %s 不存在；用 apis --grep 关键字 查" % name)
        return 1
    detail = fetch_detail(meta["code"])
    if detail.get("code") != "000000":
        print("取详情失败：%s" % detail.get("msg"))
        return 1
    data = detail.get("data") or {}
    conf = data.get("requestConfig") or {}
    print("%s —— %s" % (name, meta.get("alias") or ""))
    print("  分类：%s" % meta.get("category"))
    print("  地址：%s" % (conf.get("fullUrl") or meta.get("path")))
    print("  方法：%s" % (conf.get("requestMethod") or "GET"))
    print("  入参：")
    for param in conf.get("inputParameter") or []:
        print("    %-18s %-8s %s%s" % (param.get("name"), param.get("dataType") or "",
                                       param.get("alias") or "",
                                       "  [必填]" if param.get("isNeed") else ""))
    result = data.get("resultContent") or {}
    try:
        outputs = json.loads(result.get("outputParameter") or "[]")
    except ValueError:
        outputs = []
    print("  输出字段 %d 个%s" % (len(outputs), "" if outputs else "（文档未标注）"))
    for field in outputs[:25]:
        if isinstance(field, dict):
            print("    %-22s %s" % (field.get("name") or field.get("fieldName") or "",
                                    field.get("alias") or field.get("describe") or ""))
    return 0


def cmd_probe(argv):
    name = _arg(argv, "--name", "-n")
    params = {}
    for idx, item in enumerate(argv):
        if item in ("--param", "-p") and idx + 1 < len(argv):
            key, _, value = argv[idx + 1].partition("=")
            params[key.strip()] = value.strip()
    if not name:
        print("用法：python3 tools/cninfo.py probe --name p_gsinfo_batch --param fullname=xxx")
        return 1
    env = load_env()
    token = env.get("CNINFO_ACCESS_TOKEN", "")
    if not token:
        print("config/.env 缺 CNINFO_ACCESS_TOKEN")
        return 1
    os.environ["_CNINFO_TOKEN_FOR_REDACT"] = token
    flat = fetch_tree()
    meta = flat.get(name)
    if not meta:
        print("接口名 %s 不存在；用 apis --grep 关键字 查" % name)
        return 1
    query = dict(params)
    query["access_token"] = token
    url = "%s/%s" % (BASE, meta.get("path") or name)
    print("调用 %s（计费 1 次）" % url.split("?")[0])
    try:
        payload = http_json(url + "?" + urllib.parse.urlencode(query))
    except RuntimeError as exc:
        print("✗ %s" % redact(exc))
        return 2
    code = str(payload.get("resultcode"))
    if code != "200":
        print("✗ resultcode=%s %s" % (code, payload.get("resultmsg")))
        print("  %s" % _AUTH_HINT.get(code, "先在控制台确认该接口已订购"))
        return 2
    if not os.path.isdir(PROCESS):
        os.makedirs(PROCESS)
    raw_path = os.path.join(PROCESS, "%s.json" % name)
    with io.open(raw_path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, indent=1))
    print("原始返回已存 %s" % os.path.relpath(raw_path, ROOT))
    print(skeleton(payload))
    return 0



# ----------------------------------------------------------------- 批量采集
# 上市轨（scode 键）：年报级披露，13 个免费接口
LISTED_APIS = [
    ("stock/p_stock2100", "工商画像"),
    ("sysapi/p_sysapi1068", "公司基本资料"),
    ("stock/p_stock2107", "员工情况"),
    ("stock/p_stock2102", "高管任职"),
    ("stock/p_stock2213", "实控人"),
    ("stock/p_stock2246", "公司诉讼"),
    ("stock/p_stock2248", "受处罚"),
    ("stock/p_stock2258", "客户供应商"),
    ("bigdata/p_com_tendering", "招投标"),
    ("bigdata/p_com_patent", "专利"),
    ("bigdata/p_com_branch", "分支机构"),
    ("bigdata/p_com_socialsecurity", "工商社保"),
]
# 非上市轨（按公司名）：6 个免费接口
UNLISTED_APIS = [
    ("bigdata/p_regcyright", "软件著作权"),
    ("bigdata/p_patent", "专利"),
    ("bigdata/p_tm", "商标"),
    ("bigdata/p_dishonest", "失信"),
    ("bigdata/p_zhixinginfo", "被执行人"),
    ("bigdata/p_notices", "开庭公告"),
    ("bigdata/p_comnewslist", "新闻"),
]
# 拿到 cid 后才能调的接口（p_gsinfo_batch 收费 415，但 cid 可由融资库反查）
CID_APIS = [
    ("bigdata/p_holders", "工商股东"),
    ("bigdata/p_managers", "公司高管"),
    ("bigdata/p_branchs", "分支机构"),
    ("bigdata/p_invests", "对外投资"),
    ("bigdata/p_changes", "工商变更"),
    ("bigdata/p_APP", "APP信息"),
    ("bigdata/p_job", "招聘"),
    ("bigdata/p_financinghistory", "融资历史"),
]


def unwrap(payload):
    """统一两种返回形态，返回 (本页记录 list, 真实总数 total)。
    上市轨：records[] 直接是业务记录，total 在顶层。
    非上市轨（BIGDATA）：records[0]["0"].response.list，total 在 response 里。
    """
    records = payload.get("records") or []
    if records and isinstance(records[0], dict):
        keys = list(records[0].keys())
        if keys and keys[0].isdigit():
            inner = records[0][keys[0]] or {}
            resp = inner.get("response") or {}
            lst = resp.get("list") or []
            return lst, resp.get("total", len(lst))
    return records, payload.get("total", len(records))


def _api_get(path, params, token, timeout=60):
    query = dict(params)
    query["access_token"] = token
    return http_json("%s/%s?%s" % (BASE, path, urllib.parse.urlencode(query)), timeout=timeout)


def load_seccode_index(token, refresh=False):
    """全市场代码表索引：{证券代码: {name, secname, market, listdate}}。"""
    path = os.path.join(PROCESS, "seccode_index.json")
    if os.path.exists(path) and not refresh:
        with io.open(path, encoding="utf-8") as fh:
            return json.load(fh)
    payload = _api_get("stock/p_stock2101", {}, token)
    if str(payload.get("resultcode")) != "200":
        raise RuntimeError("拉全市场代码表失败：%s %s"
                           % (payload.get("resultcode"), payload.get("resultmsg")))
    index = {}
    for row in payload.get("records") or []:
        code = (row.get("SECCODE") or "").strip()
        if code:
            index[code] = {"name": (row.get("ORGNAME") or "").strip(),
                           "secname": row.get("SECNAME"),
                           "market": row.get("F005V"),
                           "listdate": row.get("F006D")}
    if not os.path.isdir(PROCESS):
        os.makedirs(PROCESS)
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(index, ensure_ascii=False, indent=1))
    return index


def match_listed(full_name, index):
    """按公司全称找证券代码；先精确、再去掉括号/空格后比较。"""
    norm = lambda t: re.sub(r"[（）()\s·]", "", t or "")
    target = norm(full_name)
    for code, meta in index.items():
        if norm(meta.get("name")) == target:
            return code, meta
    for code, meta in index.items():
        n = norm(meta.get("name"))
        if n and (n in target or target in n):
            return code, meta
    return None, None


def resolve_cid(full_name, token, aliases=None):
    """用融资库反查企业 cid（免费）。p_gsinfo_batch 收费 415，但它不是唯一入口。

    返回 (cid, 命中的工商全称)。找不到返回 (None, None)。
    - 关键词候选：全称 → 去后缀的核心词 → 友商清单里登记的 aliases（曾用名/品牌名）。
    - 与其它 BIGDATA 接口一样受 rows 静默归零影响，所以对每个关键词按 rows 候选轮询。
    - 融资库只覆盖有融资记录的主体；更名主体名称可能不同（例：云学堂 → 绚星智慧科技有限公司），
      这类需在 友商清单.yaml 用 aliases 写出曾用名，否则查不到。
    """
    keys = [full_name]
    core = re.sub(r"(股份有限公司|有限责任公司|有限公司)", "", full_name)
    core = re.sub(r"[（）()]", "", core).strip()
    for extra in (core,) + tuple(aliases or ()):
        if extra and extra not in keys:
            keys.append(extra)
    for attempt in range(2):         # 整体再试一轮：批量调用偶发静默空返回
        if attempt:
            time.sleep(2.0)
        for key in keys:
            for rows in (10, 20, 50, 30):
                payload = _api_get("bigdata/p_financinghistory",
                                   {"key": key, "page": 1, "rows": rows}, token)
                time.sleep(0.6)
                if str(payload.get("resultcode")) != "200":
                    break
                rows_list, total = unwrap(payload)
                if total in (0, "0", None):
                    continue
                exact = [r for r in rows_list if (r.get("fullname") or "") == full_name]
                pick = exact or [r for r in rows_list if r.get("cid")]
                if pick and (exact or key not in (full_name, core)):
                    return pick[0].get("cid"), pick[0].get("fullname")
                break
    return None, None


COLUMN_FILE = os.path.join(CONFIG, "巨潮采集列.yaml")

# 这些列是被 report / _fmt_employee 直接读取的：无论配置怎么写都必须带上，
# 否则会出现「接口 200、字段却变空」的静默事故。
CODE_REQUIRED = {
    "stock/p_stock2100": ["ORGNAME", "SECNAME", "F050V", "F007N", "F054V", "F010D",
                          "F041V", "F042V", "F034V", "F036V", "F015V", "F040V"],
    "stock/p_stock2107": ["ENDDATE", "STAFFNUM", "F003N", "F004N", "F005N", "F007N",
                          "F008N", "F009N", "F010N", "F011N", "F012N", "F013N", "F014N"],
    "stock/p_stock2102": ["DECLAREDATE", "F002V", "F009V", "F017V", "F020C", "F007D", "F008D"],
    "stock/p_stock2213": ["F004V", "F006N", "F008V"],
    "stock/p_stock2246": ["DECLAREDATE", "F005V", "F006N"],
    "stock/p_stock2248": ["DECLAREDATE", "F002V", "F003V", "F007N"],
    "bigdata/p_com_branch": ["F001V"],
}

# 实测：`@column` 只有 stock/* 组认，bigdata/* 静默忽略（返回全列、不报错）。
COLUMN_SUPPORTED_PREFIX = ("stock/", "sysapi/", "cninfo/", "info/")


def load_columns():
    """读 config/巨潮采集列.yaml → {api: [列名]}；没有文件就返回空（按全列采）。"""
    if not os.path.exists(COLUMN_FILE):
        return {}
    import yaml
    with io.open(COLUMN_FILE, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    out = {}
    for api, spec in (data.get("apis") or {}).items():
        cols = spec.get("columns") if isinstance(spec, dict) else spec
        if cols:
            out[api] = [str(c).strip() for c in cols if str(c).strip()]
    return out


def columns_for(api, configured):
    """配置列 ∪ 代码必需列；不支持的接口返回 None（= 不要传 @column）。"""
    if not api.startswith(COLUMN_SUPPORTED_PREFIX):
        return None
    cols = list(configured.get(api) or [])
    for key in CODE_REQUIRED.get(api, []):
        if key not in cols:
            if not cols:
                return None          # 没配就整段不传，别凭空缩列
            cols.append(key)
    return cols or None


def build_column_config(force=False, quiet=False):
    """从 巨潮接口映射.yaml 的 keys ∪ 代码必需列 生成 config/巨潮采集列.yaml，
    并用字段字典 + 已缓存响应做校验（键不认识 / 没在真实返回里出现 → 报出来）。"""
    import yaml
    mapping_path = os.path.join(CONFIG, "巨潮接口映射.yaml")
    wanted = {}
    if os.path.exists(mapping_path):
        with io.open(mapping_path, encoding="utf-8") as fh:
            doc = yaml.safe_load(fh) or {}

        def walk(node):
            if isinstance(node, dict):
                if node.get("api"):
                    keys = node.get("keys") or {}
                    if isinstance(keys, dict) and keys:
                        wanted.setdefault(node["api"], set()).update(keys.values())
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(doc)
    for api, keys in CODE_REQUIRED.items():
        wanted.setdefault(api, set()).update(keys)

    dict_apis = load_field_dict()
    cache_keys = cached_response_keys()
    apis, problems = {}, []
    for api in sorted(wanted):
        cols = sorted(wanted[api])
        known = (dict_apis.get(api) or {}).get("fields") or {}
        seen = cache_keys.get(api) or set()
        unknown = [c for c in cols if known and c not in known]
        absent = [c for c in cols if seen and c not in seen]
        if unknown:
            problems.append("%s：字段字典里没有这些列 %s" % (api, unknown))
        if absent:
            problems.append("%s：缓存响应里没出现过 %s（可能拼错或该企业无此列）" % (api, absent))
        apis[api] = {
            "columns": cols,
            "count": len(cols),
            "supported": api.startswith(COLUMN_SUPPORTED_PREFIX),
            "alias": (dict_apis.get(api) or {}).get("alias") or "",
            "note": "实测支持 @column" if api.startswith(COLUMN_SUPPORTED_PREFIX)
                    else "实测忽略 @column（返回全列），保留配置以便平台日后支持",
        }
    doc = {
        "_meta": {
            "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": "config/巨潮接口映射.yaml 的 keys ∪ 代码必需列（CODE_REQUIRED）",
            "note": "只对 stock/ sysapi/ cninfo/ info/ 组生效；bigdata/ 实测静默忽略。"
                    "代码必需列会被 columns_for() 强制补齐，改这里不要删它们",
            "checked": "字段字典 %d 个接口 / 缓存响应 %d 个接口" % (len(dict_apis), len(cache_keys)),
        },
        "apis": apis,
    }
    with io.open(COLUMN_FILE, "w", encoding="utf-8") as fh:
        fh.write("# 巨潮采集选列（@column）配置 —— 由 `cninfo.py columns --build` 生成，勿手改\n")
        fh.write(yaml.safe_dump(doc, allow_unicode=True, sort_keys=True, default_flow_style=False))
    return doc, problems


def cached_response_keys():
    """扫 process/cninfo/<企业>/*.json，统计每个接口实际出现过的英文字段键。"""
    out = {}
    if not os.path.isdir(PROCESS):
        return out
    for name in sorted(os.listdir(PROCESS)):
        target = os.path.join(PROCESS, name)
        if not os.path.isdir(target) or name.startswith("_"):
            continue
        for fname in os.listdir(target):
            if not fname.endswith(".json") or fname.endswith(".failed.json") or fname.startswith("_"):
                continue
            api = fname[:-5].replace("__", "/")
            try:
                with io.open(os.path.join(target, fname), encoding="utf-8") as fh:
                    payload = json.load(fh)
                records, _total = unwrap(payload)
            except (ValueError, AttributeError, TypeError):
                continue
            keys = out.setdefault(api, set())
            for row in records:
                if isinstance(row, dict):
                    keys.update(row.keys())
    return out


def cmd_columns(argv):
    """选列配置：生成 / 查看 / 校验。@column 只减返回体，不减少计费次数。"""
    if "--build" in argv:
        doc, problems = build_column_config()
        total = sum(len(v["columns"]) for v in doc["apis"].values())
        print("已生成 %s" % os.path.relpath(COLUMN_FILE, ROOT))
        print("  → %d 个接口 / %d 个列；其中实测支持 @column 的 %d 个接口" % (
            len(doc["apis"]), total,
            sum(1 for v in doc["apis"].values() if v["supported"])))
        for msg in problems:
            print("  ! %s" % msg)
        return 0
    cols = load_columns()
    if not cols:
        print("还没有选列配置：先跑 python3 tools/cninfo.py columns --build")
        return 1
    cache = cached_response_keys()
    print("%-30s %-8s %-8s %s" % ("接口", "选列", "全列", "支持"))
    for api in sorted(cols):
        print("%-30s %-8d %-8s %s" % (api, len(cols[api]),
                                       len(cache.get(api) or []) or "?",
                                       "是" if api.startswith(COLUMN_SUPPORTED_PREFIX) else "否"))
    print("\n合计 %d 个接口；`collect` 会自动带 @column，`--full-columns` 可临时关掉。" % len(cols))
    return 0


def _params_for(api, full_name, scode, cid=None):
    if cid and api not in ("bigdata/p_regcyright", "bigdata/p_patent", "bigdata/p_tm",
                           "bigdata/p_dishonest", "bigdata/p_zhixinginfo", "bigdata/p_notices",
                           "bigdata/p_comnewslist"):
        return {"cid": cid, "page": 1, "rows": 20}
    if api.startswith("bigdata/p_regcyright"):
        return {"companyname": full_name, "page": 1, "rows": 20}
    if api == "bigdata/p_patent":
        return {"applicantname": full_name, "page": 1, "rows": 20}
    if api == "bigdata/p_tm":
        return {"companyname": full_name, "rows": 20}
    if api in ("bigdata/p_dishonest", "bigdata/p_zhixinginfo"):
        return {"cname": full_name, "type": "1", "page": 1, "rows": 20}
    if api == "bigdata/p_notices":
        return {"cname": full_name}
    if api == "bigdata/p_comnewslist":
        # 参数名 cname 会被网关直接 403（返回 HTML），key 可通
        return {"key": full_name, "page": 1, "rows": 20}
    if api == "stock/p_stock2258":
        return {"scode": scode, "subid": scode}
    return {"scode": scode}


def _s(value):
    """报告里把 None/空串统一显示成短横线。"""
    return "—" if value in (None, "", "None") else value


def _fmt_employee(records):
    rows = [r for r in records if r.get("ENDDATE")]
    if not rows:
        return ["（无员工数据）"]
    latest = sorted(rows, key=lambda r: str(r.get("ENDDATE")))[-1]
    return [
        "截止 %s，员工总数 **%s**" % (latest.get("ENDDATE"), latest.get("STAFFNUM")),
        "学历：博士 %s / 硕士 %s / 本科 %s / 大专 %s / 高中及以下 %s" % tuple(
            _s(latest.get(k)) for k in ("F003N", "F004N", "F005N", "F007N", "F008N")),
        "职能：生产 %s / 销售 %s / 技术 %s / 财务 %s / 行政 %s / 其他 %s" % tuple(
            _s(latest.get(k)) for k in ("F009N", "F010N", "F011N", "F012N", "F013N", "F014N")),
    ]


def api_url(api, params):
    """可复现的接口 URL（去掉 access_token）：来源引用写这一条，而不是平台首页。"""
    # @column 只影响返回哪些列，不影响语义；写进来源 URL 会把地址拉得又长又难读，故剔除
    clean = {k: v for k, v in (params or {}).items()
             if k not in ("access_token", "@column") and v not in (None, "")}
    q = urllib.parse.urlencode(clean)
    return "%s/%s%s" % (BASE, api, ("?" + q) if q else "")


# ----------------------------------------------------------------- 字段中文化
# 巨潮的数据接口只回英文字段键（F040V、SECNAME…），原始 JSON 必须原样保留（--reuse、
# 取证核对都靠它），人读的版本另存同名 `.zh.md`。中文名不是猜的，来自**免登录**的接口
# 文档站 outputParameter.fieldChineseName（apiDoc/info），随接口一起缓存到 字段字典.json。
_TYPEISH = re.compile(r"^(string|number|int|integer|long|float|double|decimal|bool|boolean|"
                      r"date|datetime|time|varchar\w*|char\w*|text|json|object|array)"
                      r"(\s*\([\d,\s]+\))?$", re.I)
_CJK = re.compile(u"[\u4e00-\u9fff]")

# 文档 outputParameter 漏标、但代码与报告确实要读的键：只补能从取值确定的，其余一律
# 老实标「文档未标注」，不臆造。
FIELD_SUPPLEMENT = {
    "id": "主键",
    "ID": "主键",
    "cid": "企业ID",
    "fullname": "企业全称",
    "publishTime": "发布时间",
    "regdate": "注册日期",
    "appdate": "申请日期",
    "lprs": "法律状态",
    "mainipc": "主分类号",
    "highlight": "命中高亮片段",
    "patentOwnOrg": "专利权人",
    "legalperson_id": "法定代表人ID",
    "related_app_namelist": "关联应用列表",
}
# 按接口单独补标注（取值能反推出语义的才写）
FIELD_SUPPLEMENT_BY_API = {
    "stock/p_stock2246": {"F024V": "所属板块"},
    # 文档站把 investor 的中文名写成占位符 `array[]`（不是字段名），按接口覆盖
    "bigdata/p_financinghistory": {"investor": "投资方"},
}


def used_apis():
    """采集会碰到的接口（上市轨 + 非上市轨 + cid 组），去重保序。"""
    out = []
    for api, _label in list(LISTED_APIS) + list(UNLISTED_APIS) + list(CID_APIS):
        if api not in out:
            out.append(api)
    return out


def _clean_zh(eng, zh, fallback):
    """文档里偶有列错位（如 p_comnewslist 把类型填进中文名列），做一次纠偏。"""
    zh = (zh or "").strip()
    if not zh or zh.lower() == str(eng).lower() or _TYPEISH.match(zh):
        alt = (fallback or "").strip()
        if alt and not _TYPEISH.match(alt) and _CJK.search(alt):
            return alt
        return ""
    return zh


def _parse_output_fields(detail):
    """apiDoc/info 的 resultContent.outputParameter → {英文键: 中文名}。"""
    data = detail.get("data") or {}
    result = data.get("resultContent") or {}
    try:
        outs = json.loads(result.get("outputParameter") or "[]")
    except ValueError:
        outs = []
    fields = {}
    for item in outs:
        if not isinstance(item, dict):
            continue
        eng = item.get("name") or item.get("fieldName")
        if not eng:
            continue
        zh = _clean_zh(eng, item.get("fieldChineseName") or item.get("alias"), item.get("dataType"))
        if zh:
            fields[eng] = zh
    return fields


def load_field_dict(raw=False):
    """读字段字典缓存；raw=True 返回含 _meta 的完整结构。"""
    data = {}
    if os.path.exists(FIELD_CACHE):
        try:
            with io.open(FIELD_CACHE, encoding="utf-8") as fh:
                data = json.load(fh)
        except ValueError:
            data = {}
    if raw:
        data.setdefault("_meta", {})
        data.setdefault("apis", {})
        return data
    return data.get("apis") or {}


def build_field_dict(apis=None, force=False, quiet=False):
    """抓「英文字段键 → 中文字段名」并缓存。文档站免登录、不计费；已缓存且未 force 的接口跳过。"""
    flat = fetch_tree()
    store = {"_meta": {}, "apis": {}} if force else load_field_dict(raw=True)
    table = store["apis"]
    targets = list(apis or used_apis())
    touched = 0
    for api in targets:
        if not force and (table.get(api) or {}).get("fields"):
            continue
        meta = flat.get(api.split("/")[-1]) or {}
        if not meta.get("code"):
            if not quiet:
                print("   ! 接口树里没有 %s，跳过" % api)
            continue
        try:
            detail = fetch_detail(meta["code"])
        except RuntimeError as exc:
            if not quiet:
                print("   ✗ %-32s 取文档失败：%s" % (api, redact(exc)))
            continue
        table[api] = {"alias": meta.get("alias") or "", "path": meta.get("path") or "",
                      "code": meta["code"], "fields": _parse_output_fields(detail)}
        touched += 1
        if not quiet:
            print("   ✓ %-32s %-14s 字段 %d" % (api, (meta.get("alias") or "")[:12],
                                               len(table[api]["fields"])))
        time.sleep(0.15)
    store["_meta"] = {"built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                      "source": DOC_BASE + "/apiDoc/info（免登录，不消耗数据接口配额）",
                      "api_count": len(table),
                      "note": "字段中文名取自 outputParameter.fieldChineseName；"
                              "标 ◇ 的键文档未标注、按取值推断；其余未标注键原样显示英文键"}
    if not os.path.isdir(PROCESS):
        os.makedirs(PROCESS)
    with io.open(FIELD_CACHE, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(store, ensure_ascii=False, indent=1, sort_keys=True))
    return store, touched


def field_label(apis, api, key):
    """返回 (中文名, 是否推断)。推断的加 ◇，没查到的退回英文键并注明。
    优先级：按接口的显式覆盖（修文档缺陷）> 文档站缓存 > 全局补充 > 英文键。"""
    extra = (FIELD_SUPPLEMENT_BY_API.get(api) or {})
    if key in extra:
        return extra[key], True
    zh = ((apis.get(api) or {}).get("fields") or {}).get(key) or ""
    if zh:
        return zh, False
    if key in FIELD_SUPPLEMENT:
        return FIELD_SUPPLEMENT[key], True
    return key, False


def _cell(value, limit=200):
    """单元格：None→—，长文本截断，竖线转义，换行压平。"""
    if value is None or value == "":
        return "—"
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    text = text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


def _ordered_keys(records, apis, api):
    """列序：先按文档字段顺序，再放文档没标的实际键（保持出现顺序）。"""
    documented = list(((apis.get(api) or {}).get("fields") or {}).keys())
    seen = set()
    for row in records:
        if isinstance(row, dict):
            seen.update(row.keys())
    keys = [k for k in documented if k in seen]
    keys += [k for k in seen if k not in documented]
    return keys


def _label_cell(apis, api, key):
    zh, guessed = field_label(apis, api, key)
    if zh == key:
        return "%s（未标注）" % key
    return "%s（%s）%s" % (zh, key, "◇" if guessed else "")


def write_zh_md(target, api, label, payload, apis, scode=None, call=None):
    """把一份接口响应写成中文表头 markdown；返回 (文件名, 字段数, 记录数)。"""
    records, total = unwrap(payload)
    keys = _ordered_keys(records, apis, api)
    meta = apis.get(api) or {}
    if not scode:
        for row in records:
            if isinstance(row, dict) and row.get("SECCODE"):
                scode = str(row.get("SECCODE"))
                break
    fname = api.replace("/", "__") + ".zh.md"
    lines = ["# 巨潮接口字段对照：%s" % (meta.get("alias") or label or api), "",
             "- 接口：`%s` —— %s" % (api, meta.get("alias") or label or ""),
             "- 轨：%s" % ("上市轨（scode=%s）" % scode if scode else "非上市轨（按企业名 / cid）"),
             "- 请求：`%s`" % api_url(api, call or {}),
             "- 返回：resultcode=%s · 总数 %s · 本页 %d 条" % (
                 payload.get("resultcode"), total, len(records)),
             "- 渲染时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"),
             "- 中文名来源：巨潮接口文档 outputParameter.fieldChineseName（免登录）；"
             "标 ◇ 为文档未标注、按取值推断", ""]
    if not records:
        lines += ["（本次返回 0 条。先排除 rows 取值导致的静默 0——见 巨潮接口清单.md §8.6；",
                  " 确认为 0 才是「真无数据」。）", ""]
        body = io.open(os.path.join(target, fname), "w", encoding="utf-8")
        body.write("\n".join(lines))
        body.close()
        return fname, len(keys), 0

    filled = [k for k in keys
              if any(isinstance(r, dict) and r.get(k) not in (None, "") for r in records)]
    blank = [k for k in keys if k not in filled]

    if len(records) == 1:
        row = records[0]
        lines += ["| 字段中文名 | 字段键 | 值 |", "| --- | --- | --- |"]
        for key in filled:
            lines.append("| %s | `%s` | %s |" % (field_label(apis, api, key)[0]
                                                 + ("◇" if field_label(apis, api, key)[1] else ""),
                                                 key, _cell(row.get(key))))
    else:
        shown = records[:50]
        lines += ["> 共 %d 条，下表列前 %d 条。" % (len(records), len(shown)), ""]
        lines.append("| " + " | ".join(_label_cell(apis, api, k) for k in filled) + " |")
        lines.append("| " + " | ".join("---" for _ in filled) + " |")
        for row in shown:
            lines.append("| " + " | ".join(_cell(row.get(k)) for k in filled) + " |")
    if blank:
        lines += ["", "另有 %d 个字段本页全为空，未列出：%s" % (
            len(blank), "、".join("`%s`" % k for k in blank))]
    lines.append("")
    with io.open(os.path.join(target, fname), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return fname, len(filled), len(records)


def zh_payload(api, label, payload, apis, scode=None, call=None):
    """把一份响应转成**中文字段名做键**的 dict：映射嵌在里面，读的人不需要再反查字典。"""
    records, total = unwrap(payload)
    keys = _ordered_keys(records, apis, api)
    meta = apis.get(api) or {}
    if not scode:
        for row in records:
            if isinstance(row, dict) and row.get("SECCODE"):
                scode = str(row.get("SECCODE"))
                break

    fields, seen, zh_key = {}, {}, {}
    for key in keys:
        zh, guessed = field_label(apis, api, key)
        if zh == key:
            fields[key] = {"名": key, "来源": "文档未标注"}
            zh, base = key, key
        else:
            fields[key] = {"名": zh, "来源": "补充推断(◇)" if guessed else "文档站"}
            base = zh
        # 中文名可能撞车（同一接口两个键同名），撞车时补英文键消歧
        seen[base] = seen.get(base, 0) + 1
        zh_key[key] = base if seen[base] == 1 else "%s（%s）" % (base, key)

    out = collections.OrderedDict()
    out["接口"] = api
    out["接口名"] = meta.get("alias") or label or ""
    out["轨"] = "上市轨" if scode else "非上市轨"
    if scode:
        out["证券代码"] = scode
    out["请求"] = api_url(api, call or {})
    out["返回码"] = payload.get("resultcode")
    out["总数"] = total
    out["本页条数"] = len(records)
    out["字段"] = fields
    if not records:
        out["记录"] = []
        out["备注"] = "本次返回 0 条；判「真无数据」前先排除 rows 取值导致的静默 0（巨潮接口清单.md §8.6）"
    else:
        out["记录"] = [collections.OrderedDict((zh_key[k], row.get(k)) for k in keys
                                               if isinstance(row, dict) and k in row)
                       for row in records]
    return out, len(fields), len(records)


ZH_FILE = "中文数据.json"


def render_company(target, kind, scode, results, calls, apis, with_md=False):
    """把一家企业的全部接口渲染成**一份** `中文数据.json`（键=中文字段名）+ 可选逐接口 `.zh.md`。
    全程离线，不碰网络与 token；原始 `.json` 不动。"""
    call_map = dict(calls or [])
    merged = collections.OrderedDict()
    merged["企业"] = os.path.basename(target.rstrip(os.sep))
    merged["轨"] = ("上市轨" if str(kind) == "listed" or scode else "非上市轨")
    if scode:
        merged["证券代码"] = scode
    merged["生成时间"] = time.strftime("%Y-%m-%d %H:%M:%S")
    merged["说明"] = ("每接口：`字段` 给出 英文键→中文名 与来源（文档站 / 补充推断(◇) / 文档未标注），"
                      "`记录` 直接以中文字段名为键；原始英文键版本见同目录 `<组>__<接口>.json`。")
    merged["接口"] = collections.OrderedDict()
    done = []
    for api, label, code, _records, _total in results:
        if str(code) != "200":
            continue
        path = os.path.join(target, api.replace("/", "__") + ".json")
        if not os.path.exists(path):
            continue
        try:
            with io.open(path, encoding="utf-8") as fh:
                payload = json.load(fh)
        except ValueError:
            continue
        item, nfields, nrecs = zh_payload(api, label, payload, apis,
                                          scode=scode, call=call_map.get(api))
        merged["接口"][api] = item
        if with_md:
            write_zh_md(target, api, label, payload, apis, scode=scode, call=call_map.get(api))
        done.append((api, label, nfields, nrecs))
    with io.open(os.path.join(target, ZH_FILE), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(merged, ensure_ascii=False, indent=1))
    return done


def cmd_dict(argv):
    """字段字典：抓取 / 查看 / 反查（全部走免登录文档站，不消耗数据接口配额、不计费）。"""
    want_all = "--all" in argv
    force = "--force" in argv
    grep = _arg(argv, "--grep", "-g")
    one = _arg(argv, "--api", "-a")
    if grep or one:
        apis = load_field_dict()
        if not apis:
            print("字段字典为空：先跑 python3 tools/cninfo.py dict")
            return 1
        if one:
            name = one if "/" in one else None
            hits = [a for a in apis if a == name or a.split("/")[-1] == one]
            if not hits:
                print("字段字典里没有 %s；用 dict --grep 中文关键字 反查" % one)
                return 1
        else:
            hits = [a for a in apis
                    if any(grep in zh for zh in ((apis[a] or {}).get("fields") or {}).values())]
        for api in sorted(hits):
            meta = apis[api]
            print("`%s` —— %s" % (api, meta.get("alias") or ""))
            for eng, zh in (meta.get("fields") or {}).items():
                if not grep or grep in zh:
                    print("    %-24s %s" % (eng, zh))
        print("\n命中 %d 个接口" % len(hits))
        return 0
    apis = _arg(argv, "--apis")
    targets = None
    if apis:
        targets = [x.strip() for x in apis.split(",") if x.strip()]
    elif want_all:
        targets = sorted(load_field_dict().keys()) or None
        tree = fetch_tree()
        targets = sorted("%s/%s" % (m.get("path", "").split("/")[0], n) for n, m in tree.items())
        targets = [t.lstrip("/") for t in targets]
    print("字段字典：%s" % os.path.relpath(FIELD_CACHE, ROOT))
    store, touched = build_field_dict(targets, force=force)
    table = store["apis"]
    print("  → 本次更新 %d 个，共缓存 %d 个接口" % (touched, len(table)))
    total_fields = sum(len((v or {}).get("fields") or {}) for v in table.values())
    print("  → 覆盖字段 %d 个" % total_fields)
    return 0


def cmd_zh(argv):
    """离线重渲染中文表头版（`.zh.md`）：只用 process/cninfo 下已落盘的 JSON。"""
    only = _arg(argv, "--company", "-c")
    apis = load_field_dict()
    if not apis:
        print("字段字典为空：先跑 python3 tools/cninfo.py dict（免登录、不计费）")
        return 1
    yaml_path = os.path.join(CONFIG, "友商清单.yaml")
    companies = []
    if os.path.exists(yaml_path):
        import yaml
        with io.open(yaml_path, encoding="utf-8") as fh:
            companies = (yaml.safe_load(fh) or {}).get("companies") or []
    dirs = sorted(d for d in os.listdir(PROCESS)
                  if os.path.isdir(os.path.join(PROCESS, d)) and not d.startswith("_"))
    total = 0
    for name in dirs:
        full = name
        short = name
        for item in companies:
            if name == (item.get("full") or ""):
                short = item.get("short") or name
                break
        if only and only not in (full, short):
            continue
        target = os.path.join(PROCESS, name)
        payloads = {}
        for fpath in sorted(os.listdir(target)):
            if not fpath.endswith(".json") or fpath.endswith(".failed.json") or fpath.startswith("_"):
                continue
            try:
                with io.open(os.path.join(target, fpath), encoding="utf-8") as fh:
                    payloads[fpath[:-5].replace("__", "/")] = json.load(fh)
            except ValueError:
                continue
        scode, cid = "", None
        for payload in payloads.values():
            records, _t = unwrap(payload)
            for row in records:
                if not isinstance(row, dict):
                    continue
                if not scode and row.get("SECCODE"):
                    scode = str(row.get("SECCODE"))
                if not cid and row.get("cid"):
                    cid = str(row.get("cid"))
        params_path = os.path.join(target, CALL_PARAMS)
        saved = {}
        if os.path.exists(params_path):
            try:
                with io.open(params_path, encoding="utf-8") as fh:
                    saved = (json.load(fh) or {}).get("calls") or {}
            except ValueError:
                saved = {}
        calls, results = [], []
        for api in payloads:
            params = saved.get(api) or _params_for(api, name, scode, cid)
            params = {k: v for k, v in (params or {}).items() if k != "access_token"}
            calls.append((api, params))
            records, got_total = unwrap(payloads[api])
            results.append((api, "", str(payloads[api].get("resultcode")), records, got_total))
        done = render_company(target, "", scode, results, calls, apis,
                              with_md="--md" in argv)
        if not saved:
            with io.open(params_path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"track": "listed" if scode else "unlisted", "scode": scode,
                                     "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                                     "calls": dict(calls)}, ensure_ascii=False, indent=1))
        total += len(done)
        print("  %-10s %d 个文件" % (short, len(done)))
    print("共渲染 %d 个中文对照文件" % total)
    return 0


def write_report(company, kind, scode, meta, results, calls=None, zh_files=None):
    """results: [(api, label, resultcode, records, total)]；calls: [(api, params)] 用于接口粒度来源。"""
    lines = ["# 巨潮采集结果：%s" % company, ""]
    if kind == "listed":
        lines.append("- 轨：**上市轨**（scode 键，年报级披露）")
        lines.append("- 证券代码：`%s` %s · %s · 上市 %s" % (
            scode, meta.get("secname"), meta.get("market"), meta.get("listdate")))
    else:
        lines.append("- 轨：**非上市轨**（按公司名查询）")
    lines.append("- 采集时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("")
    lines.append("| 接口 | 用途 | 返回码 | 总数 | 本页条数 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for api, label, code, records, total in results:
        lines.append("| `%s` | %s | %s | %s | %d |" % (api, label, code, total, len(records)))
    lines.append("")

    by_api = {api: (code, records, total) for api, label, code, records, total in results}
    if kind == "listed":
        code, records, _t = by_api.get("stock/p_stock2100", (None, [], 0))
        if records:
            row = records[0]
            lines += ["## 工商画像", "",
                      "- 全称 / 简称：%s / %s" % (row.get("ORGNAME"), row.get("SECNAME")),
                      "- 统一社会信用代码：`%s`" % row.get("F050V"),
                      "- 注册资本 / 企业规模：%s（万元）/ %s" % (row.get("F007N"), row.get("F054V")),
                      "- 成立日期：%s" % row.get("F010D"),
                      "- 董事长 / 总经理：%s / %s" % (row.get("F041V"), row.get("F042V")),
                      "- 所属行业：%s / %s" % (row.get("F034V"), row.get("F036V")),
                      "- 主营业务：%s" % (row.get("F015V") or ""),
                      ""]
        code, records, _t = by_api.get("stock/p_stock2107", (None, [], 0))
        if records:
            lines += ["## 员工结构", ""] + ["- " + x for x in _fmt_employee(records)] + [""]
        code, records, _t = by_api.get("stock/p_stock2102", (None, [], 0))
        if records:
            active = [r for r in records if str(r.get("F020C")) == "1"]
            lines += ["## 高管（在职）", "",
                      "共 %d 条任职记录，其中在职 %d 条：" % (len(records), len(active)), ""]
            for row in active[:12]:
                lines.append("- %s · %s（学历 %s）" % (
                    _s(row.get("F002V")), _s(row.get("F009V")), _s(row.get("F017V"))))
            lines.append("")
        code, records, _t = by_api.get("stock/p_stock2213", (None, [], 0))
        if records:
            lines += ["## 实际控制人", ""]
            for row in records[:5]:
                lines.append("- %s（控股 %s%%，类型 %s）" % (
                    _s(row.get("F004V")), _s(row.get("F006N")), _s(row.get("F008V"))))
            lines.append("")
        code, records, _t = by_api.get("stock/p_stock2248", (None, [], 0))
        if records:
            lines += ["## 受处罚", ""]
            for row in records[:8]:
                lines.append("- %s · %s · 金额 %s · %s" % (
                    row.get("DECLAREDATE"), row.get("F002V"), row.get("F007N"), row.get("F003V")))
            lines.append("")
        code, records, _t = by_api.get("stock/p_stock2246", (None, [], 0))
        if records:
            lines += ["## 诉讼", "", "共 %d 条（仅列前 5）：" % len(records), ""]
            for row in records[:5]:
                lines.append("- %s · %s · 涉及金额 %s" % (
                    row.get("DECLAREDATE"), row.get("F005V"), row.get("F006N")))
            lines.append("")
        code, records, _t = by_api.get("bigdata/p_com_tendering", (None, [], 0))
        if records:
            lines += ["## 招投标", "", "共 %d 条（仅列前 5）：" % len(records), ""]
            for row in records[:5]:
                lines.append("- %s · 采购人 %s · 金额 %s" % (
                    row.get("F001V"), row.get("F005V"), row.get("F008V")))
            lines.append("")
    lines += ["## 非上市轨明细", ""] if kind != "listed" else ["## 知产与结构", ""]
    for api, label, code, records, total in results:
        if kind == "listed" and api.startswith("bigdata/p_com_patent"):
            lines.append("- %s：%s 条" % (label, total))
        elif kind == "listed" and api == "bigdata/p_com_branch":
            lines.append("- 分支机构：%s 家" % total)
        elif kind != "listed":
            lines.append("- %s（`%s`）：%s 条" % (label, api, total))
    lines.append("")
    if zh_files:
        lines += ["## 中文数据（人工阅读版）", "",
                  "> 巨潮的数据接口只回英文键（`format` 换 csv/xml/xlsx、`@column` 选列都一样），"
                  "中文名只存在于接口文档元数据里，所以映射不可避免——但它是**自动抓取**的，"
                  "且**嵌在文件里**，读的人不用反查：全部接口合并成 `中文数据.json`，"
                  "`记录` 直接以**中文字段名为键**，`字段` 段给出 `英文键 → 中文名` 与来源标记。"
                  "原始英文键版本是同目录的 `<组>__<接口>.json`，留作取证与离线重放。", "",
                  "| 接口 | 用途 | 字段 | 条数 |", "| --- | --- | --- | --- |"]
        for api, label, nfields, nrecs in zh_files:
            lines.append("| `%s` | %s | %d | %d |" % (api, label, nfields, nrecs))
        lines.append("")
    if calls:
        call_map = {api: params for api, params in calls}
        ok = [api for api, _label, code, _r, _t in results if str(code) == "200"]
        if ok:
            lines += ["## 来源登记（接口粒度，供 card.py src 使用）", "",
                      "> 引用这些数据时用下面这条 URL（不含 token）；置信度按数据性质记："
                      "接口抽取 4，能锚定公告原文 5。", ""]
            for api in ok:
                label = next(lb for a, lb, _c, _r, _t in results if a == api)
                lines.append("- `%s`（%s）：`%s`" % (api, label, api_url(api, call_map.get(api))))
            lines.append("")
    return "\n".join(lines)


# rows 敏感坑（2026-12-01 实测）：BIGDATA 组对 rows 的接受值因接口而异、甚至因企业而异，
# 传了「不合适」的 rows 会**静默返回 0**（resultcode 仍为 200，total=0，list 为空）。
#   容联 p_patent：rows=20 → 79，rows=50 → 0
#   知鸟 p_regcyright：rows=10/50 → 519，rows=20 → 0
#   云学堂 p_regcyright：只有 rows=50 → 34，10/20/30 皆 0
# 因此按候选值逐个试，直到 total>0；全部为 0 才认定「确实没有数据」。
ROWS_CANDIDATES = (50, 20, 10, 30)
CALL_INTERVAL = 0.9      # 秒，每次调用之间
RETRY_WAIT = 1.2         # 秒，换下一个 rows 候选前的等待


def fetch_with_retry(api, params, token):
    """返回 (payload, 尝试次数, 是否所有 rows 候选都为 0)。"""
    last = None
    attempts = 0
    candidates = ROWS_CANDIDATES if "rows" in params else (None,)
    for rows in candidates:
        attempts += 1
        if attempts > 1:
            time.sleep(RETRY_WAIT)
        try_params = dict(params)
        if rows is not None:
            try_params["rows"] = rows
        payload = _api_get(api, try_params, token)
        for backoff in (8, 20):          # 429 = 平台限流，退避后重试，不当作失败
            if str(payload.get("resultcode")) != "429":
                break
            time.sleep(backoff)
            payload = _api_get(api, try_params, token)
        last = payload
        if str(payload.get("resultcode")) != "200":
            return payload, attempts, False
        _records, total = unwrap(payload)
        if total not in (0, "0", None):
            return payload, attempts, False
    return last, attempts, True


def cmd_collect(argv):
    only = _arg(argv, "--company", "-c")
    out_root = _arg(argv, "--out", "-o") or PROCESS
    reuse = "--reuse" in argv
    card = _arg(argv, "--write-card")
    full_cols = "--full-columns" in argv
    column_cfg = {} if full_cols else load_columns()
    env = load_env()
    token = env.get("CNINFO_ACCESS_TOKEN", "")
    if not token and not reuse:
        print("config/.env 缺 CNINFO_ACCESS_TOKEN")
        return 1
    if token:
        os.environ["_CNINFO_TOKEN_FOR_REDACT"] = token
    try:
        index = load_seccode_index(token)
    except RuntimeError as exc:
        if not reuse:
            print("✗ %s" % redact(exc))
            return 2
        print("! 代码表缓存不可用，按非上市轨处理：%s" % redact(exc))
        index = {}

    companies = []
    path = os.path.join(CONFIG, "友商清单.yaml")
    listed_in_file = []
    if os.path.exists(path):
        import yaml
        with io.open(path, encoding="utf-8") as fh:
            listed_in_file = (yaml.safe_load(fh) or {}).get("companies") or []
    if only:
        # 优先在清单里按 简称/全称 匹配，以便带上 aliases
        hit = [c for c in listed_in_file if only in (c.get("short"), c.get("full"))]
        companies = hit or [{"short": only, "full": only}]
    else:
        if not listed_in_file:
            print("config/友商清单.yaml 不存在或为空；用 --company 指定单家")
            return 1
        companies = listed_in_file

    if not os.path.isdir(out_root):
        os.makedirs(out_root)
    summary = []
    for item in companies:
        full = item.get("full") or item.get("short")
        short = item.get("short") or full
        aliases = item.get("aliases") or []
        scode, meta = match_listed(full, index)
        kind = "listed" if scode else "unlisted"
        apis = list(LISTED_APIS) if scode else list(UNLISTED_APIS)
        cid = cid_name = None
        if item.get("skip_cid") and not scode:
            # 友商清单标了 skip_cid：卡片对象只是该法人主体下的一个产品，主体级的 cid 组不采
            print("   – 友商清单 skip_cid=true，不跑 %d 个 cid 依赖接口" % len(CID_APIS))
        elif not scode and not reuse:
            try:
                cid, cid_name = resolve_cid(full, token, aliases)
            except RuntimeError as exc:
                print("   ! cid 反查失败：%s" % redact(exc))
            if cid:
                print("   → 融资库反查到 cid=%s（%s）" % (cid, cid_name))
                apis += CID_APIS
            else:
                print("   ! 融资库未命中 cid，跳过 %d 个 cid 依赖接口" % len(CID_APIS))
        elif reuse and not scode and not item.get("skip_cid"):
            # 离线：cid 从已缓存的融资历史里反查（该接口每条记录都带 cid）
            cached_fin = os.path.join(out_root, full, "bigdata__p_financinghistory.json")
            if os.path.exists(cached_fin):
                try:
                    with io.open(cached_fin, encoding="utf-8") as fh:
                        rows, _t = unwrap(json.load(fh))
                except ValueError:
                    rows = []
                for row in rows:
                    if isinstance(row, dict) and row.get("cid"):
                        cid = str(row["cid"])
                        break
            if cid:
                print("   → 缓存里反查到 cid=%s，复用 %d 个 cid 依赖接口" % (cid, len(CID_APIS)))
                apis += CID_APIS
            else:
                print("   ! 缓存里没有 cid，跳过 %d 个 cid 依赖接口" % len(CID_APIS))
        print("== %s（%s）→ %s" % (short, full, "上市轨 " + scode if scode else "非上市轨"))
        target = os.path.join(out_root, full)
        if not os.path.isdir(target):
            os.makedirs(target)
        results = []
        calls = []
        token_dead = False
        only_apis = {x.strip() for x in (_arg(argv, "--only") or "").split(",") if x.strip()}
        for api, label in apis:
            # --only p_patent,p_regcyright：只联网重采点名的接口，其余接口沿用本地缓存（不计费）
            api_reuse = reuse or (only_apis and api.split("/")[-1] not in only_apis)
            params = _params_for(api, full, scode, cid)
            cols = columns_for(api, column_cfg)
            if cols:
                params["@column"] = ",".join(cols)   # 只减返回体，不减少计费次数
            calls.append((api, params))
            cached = os.path.join(target, api.replace("/", "__") + ".json")
            if api_reuse and os.path.exists(cached):
                with io.open(cached, encoding="utf-8") as fh:
                    payload = json.load(fh)
                tries, zero_warn = 1, False
            elif api_reuse:
                print("   – %-28s 无本地缓存，跳过（--reuse 不联网）" % api)
                results.append((api, label, "SKIP", [], 0))
                continue
            else:
                try:
                    payload, tries, zero_warn = fetch_with_retry(api, params, token)
                except RuntimeError as exc:
                    print("   ✗ %-28s %s" % (api, redact(exc)))
                    results.append((api, label, "ERR", [], 0))
                    continue
                time.sleep(CALL_INTERVAL)
            code = str(payload.get("resultcode"))
            if code == "405":
                print("   ✗ %-28s 405 token过期，中止本家企业（不覆盖已有数据）" % api)
                results.append((api, label, "405", [], 0))
                token_dead = True
                break
            records, total = unwrap(payload)
            flag = "✓" if code == "200" else "✗"
            note = ""
            if zero_warn:
                note = "（重试 %d 次仍为 0，可能真无数据，也可能被限流）" % tries
            if cols and code == "200" and records:
                got = set()
                for row in records:
                    if isinstance(row, dict):
                        got.update(row.keys())
                extra = got - set(cols)
                note += "（选列 %d 生效%s）" % (
                    len(got), "，但多返回 %d 列" % len(extra) if extra else "")
            # 「重试后仍为 0」多半是限流而非真无数据：本地已有非空成功数据时不覆盖，沿用旧数据
            # （2026-12-02 事故：一次全量重采把容联的专利/软著/融资历史等好数据冲成了 0）
            if code == "200" and zero_warn and not api_reuse and os.path.exists(cached):
                try:
                    with io.open(cached, encoding="utf-8") as fh:
                        old = json.load(fh)
                    old_records, old_total = unwrap(old)
                except (ValueError, OSError):
                    old_records, old_total = [], 0
                if old_total:
                    print("   ≈ %-28s 本次返回 0（疑似限流），保留本地已有数据 总数=%s" % (api, old_total))
                    results.append((api, label, "200", old_records, old_total))
                    continue
            print("   %s %-28s %s 总数=%s 本页=%d%s" % (flag, api, code, total, len(records), note))
            results.append((api, label, code, records, total))
            # 失败响应绝不覆盖已成功落盘的数据（2026-12-01 事故：token 中途过期把好数据全冲掉了）
            if code == "200":
                out_path = os.path.join(target, api.replace("/", "__") + ".json")
            else:
                out_path = os.path.join(target, api.replace("/", "__") + ".failed.json")
            with io.open(out_path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False, indent=1))
        ok_any = any(r[2] == "200" for r in results)
        zh_files = []
        if ok_any:
            apis = load_field_dict() or build_field_dict(quiet=True)[0]["apis"]
            zh_files = render_company(target, kind, scode, results, calls, apis,
                                      with_md="--with-md" in argv)
            report = write_report(full, kind, scode, meta or {}, results, calls, zh_files)
            with io.open(os.path.join(target, "采集结果.md"), "w", encoding="utf-8") as fh:
                fh.write(report)
        else:
            print("   ! 本次无任何成功调用，保留上一次的 采集结果.md 不动")
        # 记录每接口的实际入参（去掉 token），供日后离线重渲染/复现，避免只有裸接口名
        safe_calls = {api: {k: v for k, v in (params or {}).items() if k != "access_token"}
                      for api, params in calls}
        with io.open(os.path.join(target, CALL_PARAMS), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"track": kind, "scode": scode or "",
                                 "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                                 "calls": safe_calls}, ensure_ascii=False, indent=1))
        if card and ok_any:
            try:
                write_card(card, target)
            except RuntimeError as exc:
                print("   ! 写卡失败：%s" % exc)
        if token_dead:
            print("   ! token 已过期：到「个人中心 → 我的凭证」重新获取，覆盖 config/.env 的 CNINFO_ACCESS_TOKEN")
        ok = sum(1 for r in results if r[2] == "200")
        summary.append((short, full, kind, scode, ok, len(results)))
        print("   → 成功 %d/%d，报告 %s" % (ok, len(results),
                                          os.path.relpath(os.path.join(target, "采集结果.md"), ROOT)))
    print("\n汇总：")
    for short, full, kind, scode, ok, total in summary:
        print("  %-8s %-6s %-10s %d/%d" % (short, kind, scode or "-", ok, total))
    return 0


def cmd_src(argv):
    """把某接口的取证登记成卡片来源（接口 + 实际查询词），不登记平台首页。
    无 --card 时只打印可复制命令，便于人工/Agent 核对后再登记。"""
    api = _arg(argv, "--api", "-a")
    card = _arg(argv, "--card", "-c")
    label = _arg(argv, "--label", "-l") or ""
    params = {}
    for idx, item in enumerate(argv):
        if item in ("--param", "-p") and idx + 1 < len(argv):
            key, _sep, value = argv[idx + 1].partition("=")
            if key:
                params[key] = value
    if not api:
        print("用法：cninfo.py src --api stock/p_stock2107 --param scode=300380 "
              "[--card output/情报卡/安硕技术.md] [--label 员工情况]")
        return 1
    url = api_url(api, params)
    if not card:
        print(url)
        print("python3 tools/card.py src <卡> --id cninfo-api --url '%s' --excerpt '%s'"
              % (url, label or api))
        return 0
    card_py = os.path.join(HERE, "card.py")
    proc = subprocess.run([sys.executable, card_py, "src", card, "--id", "cninfo-api",
                           "--url", url, "--excerpt", label or api],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    return proc.returncode


# ----------------------------------------------------------------- 由采集落卡（--write-card）

def card_field_index(card_path):
    """从卡片正文解析 {字段中文名: 字段ID}，与 qcc.py 同规则。"""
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
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True)
    return proc.returncode, proc.stdout, proc.stderr


def register_source(card_path, url, label=""):
    """按「接口 + 查询词」登记 cninfo-api 来源；同一 URL 复用编号（幂等）。"""
    if os.path.exists(card_path):
        with io.open(card_path, encoding="utf-8") as fh:
            for line in fh:
                if not re.match(r"^\|\s*\[S\d+\]\s*\|", line):
                    continue
                c = [x.strip() for x in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
                if len(c) >= 6 and c[2] == "cninfo-api" and c[4] == url:
                    return c[0].strip("[]")
    rc, out, err = run_card(["src", card_path, "--id", "cninfo-api", "--url", url,
                             "--excerpt", label or url])
    m = re.search(r"\[(S\d+)\]", out or "")
    if rc != 0 or not m:
        raise RuntimeError("登记来源失败：%s" % (err or out)[:300])
    return m.group(1)


CARD_FIELD_RE = re.compile(r"<!-- field:([\w-]+) -->(.*?)<!-- /field -->", re.S)


def card_current_value(text, fid):
    """卡片里某字段当前的值单元格（未采集返回空串）。用于幂等判断。"""
    m = next((x for x in CARD_FIELD_RE.finditer(text) if x.group(1) == fid), None)
    if not m:
        return None
    rows = [line for line in m.group(2).split("\n") if line.startswith("|")]
    if len(rows) < 3:
        return ""
    cells = [c.strip() for c in re.split(r"(?<!\\)\|", rows[2].strip().strip("|"))]
    return cells[0] if cells else ""


def refresh_source_excerpt(card_path, sid, api, excerpt):
    """把接口来源行的「摘录」换成中文字段名版本。
    旧行摘录是 `stock/p_stock2107 员工总规模` 这种机器串，重跑后应是
    `员工情况表（stock/p_stock2107）：中文字段 员工总数、截止日期…`。"""
    if not os.path.exists(card_path):
        return False
    with io.open(card_path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    pattern = re.compile(r"^(\|\s*\[%s\]\s*\|[^|]*\|\s*cninfo-api\s*\|)([^|]*)(\|.*)$" % sid)
    changed = False
    for idx, line in enumerate(lines):
        m = pattern.match(line)
        if not m:
            continue
        current = m.group(2).strip()
        if current != excerpt:
            lines[idx] = m.group(1) + " " + excerpt.replace("|", "\\|") + " " + m.group(3)
            changed = True
    if changed:
        with io.open(card_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
    return changed


def _rows(by_api, api):
    return by_api.get(api, (None, [], 0))[1]


def _num(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _branch_short(name, prefix):
    """分支名去掉统一主体前缀（「XX股份有限公司深圳分公司」→「深圳分公司」），独立子公司全名保留。"""
    if prefix and name and name.startswith(prefix):
        return name[len(prefix):] or name
    return name


# --------------------------------------- 由**中文字段名**落卡（`中文数据.json` → 情报卡）
#
# 取值一律走中文字段名（`中文数据.json` 里 `记录` 的键），不硬编码 F003V 这类英文键：
#   · 中文名来自文档站元数据，接口改版时重跑 `dict` 即可，本段不用跟着改键；
#   · 别人读卡片值能直接对上「员工总数=3534」，不必再查 STAFFNUM 是什么；
#   · 来源登记的摘录列同样写中文名，回查时不依赖字段字典。
# 全程离线：只读 process/cninfo/<全称>/中文数据.json（`请求` 段已带接口 URL），不联网、不计费。

def load_zh(target):
    """读一家企业的 中文数据.json；没有/损坏返回 None。"""
    path = os.path.join(target, ZH_FILE)
    if not os.path.exists(path):
        return None
    try:
        with io.open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError:
        return None


def _zblock(zh, api):
    return (zh.get("接口") or {}).get(api) or {}


def _zrecs(zh, api):
    return _zblock(zh, api).get("记录") or []


def _ztotal(zh, api):
    return _zint(_zblock(zh, api).get("总数"))


def _zint(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _zkey(zh, api, label):
    """中文字段名 → 记录里真正的键（同接口重名时会写成「中文名（英文键）」）。"""
    for row in _zrecs(zh, api):
        if not isinstance(row, dict):
            continue
        if label in row:
            return label
        for key in row:
            if isinstance(key, str) and key.startswith(label + "（"):
                return key
    return label


def _z(zh, api, row, label, default=""):
    """按中文字段名取值；None/空串/空列表一律退成 default。"""
    if not isinstance(row, dict):
        return default
    value = row.get(_zkey(zh, api, label))
    if value is None or value == "" or value == []:
        return default
    return value


def _zs(zh, api, row, label, default="—"):
    value = _z(zh, api, row, label)
    if isinstance(value, (list, dict)):
        return _zflat(value) or default
    return str(value) if value is not None else default


def _zflat(value, sep="、"):
    """当事人/股东这类嵌套结构压成一行名字。"""
    if isinstance(value, list):
        out = []
        for item in value:
            if isinstance(item, dict):
                name = item.get("name") or item.get("企业名称") or item.get("公司名称")
                if name:
                    out.append(str(name))
            elif item not in (None, ""):
                out.append(str(item))
        return sep.join(out)
    if isinstance(value, dict):
        return str(value.get("name") or "")
    return "" if value is None else str(value)


def _money(value):
    """金额：能转成数字才算；「详见公告正文」这类文本返回 None。"""
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(_zflat(value).replace(",", "").strip())
    except ValueError:
        return None


def _api_zh_fields(zh, api):
    """该接口的中文字段名（保持列序、去重）：优先取 `记录` 里实际出现的键；
    0 条时退回 `字段` 段的映射（否则摘录会空着）。"""
    keys = []
    for row in _zrecs(zh, api):
        if isinstance(row, dict):
            for key in row:
                if key not in keys:
                    keys.append(key)
    if not keys:
        for item in (_zblock(zh, api).get("字段") or {}).values():
            name = (item or {}).get("名")
            if name and name not in keys:
                keys.append(name)
    return keys


def _cap(zh, api):
    """本页条数 < 总数时提示截断，避免把「取前 N 条」当全量。"""
    total, page = _ztotal(zh, api), len(_zrecs(zh, api))
    return "" if page >= total else "（本页取前 %d 条，总数 %d）" % (page, total)


def card_payload_zh(zh):
    """`中文数据.json` → [(字段名, 值, 接口, 置信度, 摘录)]。
    取不到的字段不产出（宁可留空，也不拿别的口径凑数）；摘录列写中文字段名做证据。"""
    out = []
    org = str(zh.get("企业") or "")

    def add(field, value, api, excerpt, conf=4):
        if value and value not in ("—", "；"):
            out.append((field, str(value), api, conf, excerpt))

    # ── 上市轨：员工结构（年报分学历/分职能，唯一能给岗位配比的来源）──
    api = "stock/p_stock2107"
    rows = _zrecs(zh, api)
    if rows:
        rows = sorted(rows, key=lambda r: str(_z(zh, api, r, "截止日期", "")))
        latest, date = rows[-1], _zs(zh, api, rows[-1], "截止日期")
        staff = _zint(_z(zh, api, latest, "员工总数"))
        if staff and date != "—":
            add("员工总规模", "%d 人（截至 %s，年报披露口径）" % (staff, date), api,
                "员工情况表：员工总数=%d，截止日期=%s" % (staff, date))
        duties = [(lab, _zint(_z(zh, api, latest, lab))) for lab in
                  ("生产人员", "技术人员", "销售人员", "财务人员", "行政人员", "其他人员")]
        duties = [(lab, n) for lab, n in duties if n]
        if staff and duties:
            add("全员岗位结构占比（研发/产品/运营/销售/职能）",
                "；".join("%s %d（%.1f%%）" % (lab, n, n * 100.0 / staff) for lab, n in duties)
                + "（%s）" % date, api,
                "员工情况表：" + "，".join("%s=%d" % (lab, n) for lab, n in duties))
            tech = _zint(_z(zh, api, latest, "技术人员"))
            if tech:
                add("研发人员占比", "%d / %d = %.1f%%（%s，技术人员/员工总数）"
                    % (tech, staff, tech * 100.0 / staff, date), api,
                    "员工情况表：技术人员=%d，员工总数=%d" % (tech, staff))
        edu = [(lab, _zint(_z(zh, api, latest, lab))) for lab in
               ("博士人数", "硕士人数", "本科人数", "大专人数", "高中及以下人数(其他)")]
        edu = [(lab.replace("人数", ""), n) for lab, n in edu if n]
        if edu:
            add("学历结构", " / ".join("%s %d" % (lab, n) for lab, n in edu) + "（%s）" % date, api,
                "员工情况表：" + "，".join("%s=%d" % (lab, n) for lab, n in edu))
        series = [(str(_z(zh, api, r, "截止日期", "")), _zint(_z(zh, api, r, "员工总数"))) for r in rows]
        series = [(d, n) for d, n in series if n and d.endswith("12-31")]
        if len(series) >= 3:
            (d0, n0), (dl, nl) = series[0], series[-1]
            peak_d, peak = max(series, key=lambda x: x[1])
            add("人员扩张/收缩节奏", "%s %d 人 → %s %d 人（%+d 人，%+.1f%%）；峰值 %s %d 人，近 %d 个年报口径"
                % (d0[:4], n0, dl[:4], nl, nl - n0, (nl - n0) * 100.0 / n0, peak_d[:4], peak, len(series)),
                api, "员工情况表：员工总数 %s…%s，峰值 %d（%s）"
                % ("%d(%s)" % (n0, d0[:4]), "%d(%s)" % (nl, dl[:4]), peak, peak_d[:4]))

    # ── 上市轨：高管任职（含在职标记与学历）────────────────────────
    api = "stock/p_stock2102"
    rows = _zrecs(zh, api)
    if rows:
        people = collections.OrderedDict()
        for row in rows:
            if str(_z(zh, api, row, "是否在职")) not in ("1", "是", "True"):
                continue
            name = _zs(zh, api, row, "姓名")
            if not name or name == "—":
                continue
            item = people.setdefault(name, {"pos": [], "edu": ""})
            pos = _zs(zh, api, row, "职务名称")
            if pos != "—" and pos not in item["pos"]:
                item["pos"].append(pos)
            if not item["edu"] and _zs(zh, api, row, "最高学历") != "—":
                item["edu"] = _zs(zh, api, row, "最高学历")
        if people:
            text = "；".join("%s · %s%s" % (k, "、".join(v["pos"]),
                                            "（%s）" % v["edu"] if v["edu"] else "")
                             for k, v in people.items())
            add("高管团队名单", "在职 %d 人（共 %d 条任职记录）：%s" % (len(people), len(rows), text), api,
                "管理人员任职情况：是否在职=1 共 %d 条，字段 姓名/职务名称/最高学历" % len(people))

    # ── 上市轨：实控人 / 诉讼 / 处罚 / 招投标 / 专利 / 分支机构 ────
    api = "stock/p_stock2213"
    rows = _zrecs(zh, api)
    if rows:
        rows = sorted(rows, key=lambda r: -(_money(_z(zh, api, r, "控股比例")) or 0))
        top = rows[0]
        name = _zs(zh, api, top, "实际控制人名称")
        ratio = _money(_z(zh, api, top, "控股比例"))
        text = "%s（控股 %.3f%%，控制类型 %s" % (name, ratio or 0, _zs(zh, api, top, "控制类型"))
        if _zs(zh, api, top, "实际控制人类型") != "—":
            text += "，实控人类型 %s" % _zs(zh, api, top, "实际控制人类型")
        text += "）"
        others = [r for r in rows[1:] if _money(_z(zh, api, r, "控股比例")) not in (None, ratio)]
        if others:
            text += "；另有 %d 条不同口径（%s）" % (
                len(others), "、".join("%.1f%%" % (_money(_z(zh, api, r, "控股比例")) or 0) for r in others))
        add("实控人", text, api, "股东实际控制人：实际控制人名称=%s，控股比例=%.3f%%" % (name, ratio or 0))

    api = "stock/p_stock2246"
    rows = _zrecs(zh, api)
    if rows:
        amounts = [m for m in (_money(_z(zh, api, r, "涉及金额")) for r in rows) if m]
        reasons = collections.Counter(_zs(zh, api, r, "案由") for r in rows)
        years = sorted({_zs(zh, api, r, "公告日期")[:4] for r in rows if _zs(zh, api, r, "公告日期") != "—"})
        text = "公司诉讼 %d 条%s，公告年份 %s–%s" % (len(rows), _cap(zh, api), years[0], years[-1])
        if amounts:
            text += "；涉及金额披露 %d 条，合计 %.2f（接口原值）" % (len(amounts), sum(amounts))
        top = "、".join("%s(%d)" % (k, v) for k, v in reasons.most_common(3) if k != "—")
        if top:
            text += "；案由前 3：%s" % top
        add("经营风险", text, api, "公司诉讼：%d 条，字段 案由/涉及金额/公告日期" % len(rows))

    api = "stock/p_stock2248"
    rows = _zrecs(zh, api)
    if rows:
        kinds = collections.Counter(_zs(zh, api, r, "处罚类型") for r in rows)
        money = [m for m in (_money(_z(zh, api, r, "处罚金额")) for r in rows) if m]
        text = "受处罚 %d 条%s：%s" % (len(rows), _cap(zh, api),
                                    "、".join("%s %d 条" % (k, v) for k, v in kinds.most_common()))
        if money:
            text += "；罚款 %.0f 万元（%.0f 元，共 %d 条）" % (sum(money) / 10000.0, sum(money), len(money))
        dates = sorted(d for d in (_zs(zh, api, r, "公告日期")[:10] for r in rows) if d != "—")
        if dates:
            text += "；最近一次 %s" % dates[-1]
        add("合规情况", text, api, "受处罚表：%d 条，字段 处罚类型/处罚金额/处罚部门" % len(rows))

    api = "bigdata/p_com_tendering"
    rows = _zrecs(zh, api)
    if rows:
        prov = list(collections.OrderedDict.fromkeys(
            _zs(zh, api, r, "省份") for r in rows if _zs(zh, api, r, "省份") != "—"))
        money = [m for m in (_money(_z(zh, api, r, "项目金额")) for r in rows) if m]
        sample = "；".join("%s（%s，%s）" % (_zs(zh, api, r, "项目名称")[:26],
                                            _zs(zh, api, r, "采购人")[:16],
                                            _zs(zh, api, r, "项目金额"))
                           for r in rows[:3])
        text = "招投标 %d 条%s，覆盖 %d 个省份" % (len(rows), _cap(zh, api), len(prov))
        if money:
            text += "；有金额披露 %d 条（%s）" % (len(money), " / ".join("%.0f" % m for m in sorted(money)))
        add("重大战略合作", text + "。近期：" + sample, api,
            "招投标：%d 条，字段 项目名称/采购人/项目金额/省份" % len(rows))
        buyers = [b for b in (_zs(zh, api, r, "采购人") for r in rows) if b != "—"]
        add("政企合作", "政企/金融机构采购方 %d 家，省份分布：%s；采购人示例：%s"
            % (len(set(buyers)), "、".join(prov[:12]) if prov else "—",
               "、".join(list(collections.OrderedDict.fromkeys(buyers))[:6])), api,
            "招投标：采购人 %d 家，省份 %d 个" % (len(set(buyers)), len(prov)))

    api = "bigdata/p_com_patent"
    rows = _zrecs(zh, api)
    if rows:
        kinds = collections.Counter(v for v in (_zs(zh, api, r, "专利类型") for r in rows)
                                   if v not in ("—", ""))
        text = "专利 %d 条%s" % (_ztotal(zh, api) or len(rows), _cap(zh, api))
        if kinds:
            text += "（%s）" % "、".join("%s %d" % (k, v) for k, v in kinds.most_common())
        add("核心专利数量", text, api, "沪深AB股专利列表：总数=%d，字段 专利类型" % (_ztotal(zh, api) or len(rows)))
        names = []
        for row in rows:
            name = _zs(zh, api, row, "专利名称")
            if name == "—":
                continue
            item = "%s（%s，%s）" % (name, _zs(zh, api, row, "申请日期"), _zs(zh, api, row, "发明人"))
            names.append(item)
        if names:
            add("核心专利", "%d 条：%s" % (len(names), "；".join(names)), api,
                "沪深AB股专利列表：字段 专利名称/申请日期/发明人/专利类型")

    api = "bigdata/p_com_branch"
    rows = _zrecs(zh, api)
    if rows:
        alive = [r for r in rows if "存续" in _zs(zh, api, r, "分支机构经营状态")
                 or "在营" in _zs(zh, api, r, "分支机构经营状态")]
        short = []
        for row in rows:
            name = _zs(zh, api, row, "分支机构名称")
            if name != "—":
                short.append(_branch_short(name, org))
        add("全国/海外分子公司/研发中心分布",
            "共 %d 家（存续 %d / 其他 %d）：%s" % (len(rows), len(alive), len(rows) - len(alive),
                                                 "；".join(short[:24])), api,
            "沪深AB股分支机构：%d 家，字段 分支机构名称/分支机构经营状态" % len(rows))

    # ── 非上市轨：工商侧（股东/融资/对外投资/分支/高管/变更）────────
    api = "bigdata/p_holders"
    rows = _zrecs(zh, api)
    if rows:
        rows = sorted(rows, key=lambda r: -(_money(_z(zh, api, r, "出资比例")) or 0))
        top = rows[0]
        name = _zs(zh, api, top, "股东名称")
        ratio = _money(_z(zh, api, top, "出资比例")) or 0
        kinds = collections.Counter(_zs(zh, api, r, "类型") for r in rows)
        text = "%s（直接出资 %.3f%%；股东 %d 名，其中自然人 %d / 机构 %d）" % (
            name, ratio, len(rows), kinds.get("P", 0), kinds.get("E", 0))
        add("实控人", text, api, "工商股东：股东名称=%s，出资比例=%.3f%%" % (name, ratio))
        inst = [(_zs(zh, api, r, "股东名称"), _money(_z(zh, api, r, "出资比例")) or 0)
                for r in rows if _zs(zh, api, r, "类型") == "E"]
        # 有融资历史时投资人以融资披露为准（下面 p_financinghistory 段会覆盖本字段）
        if inst and not _zrecs(zh, "bigdata/p_financinghistory"):
            add("主要投资方", "；".join("%s（%.2f%%）" % (n, p) for n, p in inst), api,
                "工商股东：机构股东 %d 家，字段 股东名称/出资比例/类型" % len(inst))

    api = "bigdata/p_financinghistory"
    rows = _zrecs(zh, api)
    if rows:
        rows = sorted(rows, key=lambda r: str(_z(zh, api, r, "日期", "")))
        rounds = " → ".join("%s（%s，%s）" % (_zs(zh, api, r, "轮次"), _zs(zh, api, r, "日期"),
                                             _zs(zh, api, r, "金额")) for r in rows)
        add("融资轮次", "共 %d 轮：%s" % (len(rows), rounds), api,
            "融资历史：%d 轮，字段 轮次/日期/金额/投资方" % len(rows))
        last = rows[-1]
        add("最新融资时间&金额", "%s · %s · %s（投资方 %s）" % (
            _zs(zh, api, last, "日期"), _zs(zh, api, last, "轮次"), _zs(zh, api, last, "金额"),
            _zs(zh, api, last, "投资方")), api,
            "融资历史：末条 日期=%s，轮次=%s，金额=%s" % (
                _zs(zh, api, last, "日期"), _zs(zh, api, last, "轮次"), _zs(zh, api, last, "金额")))
        investors = []
        for row in rows:
            for name in _zflat(_z(zh, api, row, "投资方")).split("、"):
                if name and name not in investors:
                    investors.append(name)
        if investors:
            add("主要投资方", "、".join(investors) + "（融资 %d 轮的披露投资方）" % len(rows), api,
                "融资历史：投资方=%s" % "、".join(investors))

    api = "bigdata/p_invests"
    rows = _zrecs(zh, api)
    if rows:
        alive = [r for r in rows if "存续" in _zs(zh, api, r, "被投资企业经营状态")
                 or "在营" in _zs(zh, api, r, "被投资企业经营状态")]
        pairs = sorted((((_money(_z(zh, api, r, "投资占比")) or 0), _zs(zh, api, r, "被投资企业名称")) for r in rows),
                       reverse=True)
        add("上下游生态布局", "对外投资 %d 家%s（存续 %d）：%s"
            % (len(rows), _cap(zh, api), len(alive),
               "；".join("%s（%.2f%%）" % (n, p) for p, n in pairs[:12] if n != "—")), api,
            "对外投资：%d 家，字段 被投资企业名称/投资占比/被投资企业经营状态" % len(rows))

    api = "bigdata/p_branchs"
    rows = _zrecs(zh, api)
    if rows and org:
        # cid 口径会把「关联公司」一并带出：只有名称以本企业全称开头的才是真分支
        mine = [r for r in rows if _zs(zh, api, r, "分支机构名称").startswith(org)]
        related = len(rows) - len(mine)
        if mine:
            alive = [r for r in mine if "存续" in _zs(zh, api, r, "分支机构经营状态")
                     or "在营" in _zs(zh, api, r, "分支机构经营状态")]
            cities = []
            for row in mine:
                short = _zs(zh, api, row, "分支机构名称")[len(org):]
                m = re.match(r"(.+?)(?:第[一二三四五六七八九十]+)?分公司$", short or "")
                if m:
                    cities.append(m.group(1))
            text = "分公司 %d 家（存续 %d / 注销·吊销 %d）：%s" % (
                len(mine), len(alive), len(mine) - len(alive),
                "、".join(list(collections.OrderedDict.fromkeys(cities))) or "—")
            if related:
                text += "；另有 %d 家关联企业（cid 口径带出，非本企业分支，未计入）" % related
            add("全国/海外分子公司/研发中心分布", text, api,
                "分支机构：%d 条，其中名称以「%s」开头 %d 家" % (len(rows), org, len(mine)))

    api = "bigdata/p_managers"
    rows = _zrecs(zh, api)
    if rows:
        people = collections.OrderedDict()
        for row in rows:
            name = _zs(zh, api, row, "姓名")
            if name == "—":
                continue
            people.setdefault(name, [])
            pos = _zs(zh, api, row, "职位")
            if pos != "—" and pos not in people[name]:
                people[name].append(pos)
        if people:
            add("高管团队名单", "%d 人：%s" % (len(people), "；".join(
                "%s · %s" % (k, "、".join(v)) for k, v in people.items())), api,
                "公司高管：%d 人（按姓名合并同人多职位），字段 姓名/职位" % len(people))

    api = "bigdata/p_changes"
    rows = _zrecs(zh, api)
    if rows:
        kinds = collections.Counter(_zs(zh, api, r, "变更项目") for r in rows)
        dates = sorted(d for d in (_zs(zh, api, r, "变更时间") for r in rows) if d != "—")
        add("近期组织调整", "工商变更 %d 条%s，%s–%s；高频变更项：%s" % (
            _ztotal(zh, api) or len(rows), _cap(zh, api), dates[0][:10] if dates else "—",
            dates[-1][:10] if dates else "—",
            "、".join("%s %d 次" % (k, v) for k, v in kinds.most_common(4))), api,
            "工商变更：变更项目/变更时间，含董事监事经理备案变更")

    # ── 非上市轨：诉讼·合规·知产·产品 ───────────────────────────
    api = "bigdata/p_notices"
    rows = _zrecs(zh, api)
    if rows:
        reasons = collections.Counter(v for v in (_zs(zh, api, r, "案由") for r in rows)
                                     if v not in ("—", ""))
        courts = collections.Counter(v for v in (_zs(zh, api, r, "法院") for r in rows)
                                     if v not in ("—", ""))
        text = "开庭公告 %d 条%s" % (_ztotal(zh, api) or len(rows), _cap(zh, api))
        if reasons:
            text += "；案由前 3：%s" % "、".join("%s(%d)" % (k, v) for k, v in reasons.most_common(3))
        if courts:
            text += "；受理法院 %d 家（%s…）" % (len(courts), courts.most_common(1)[0][0])
        add("经营风险", text, api, "开庭公告列表：总数=%d，字段 案由/法院/开庭日期(时间)"
            % (_ztotal(zh, api) or len(rows)))

    zero = []
    for api, label in (("bigdata/p_dishonest", "失信被执行人"), ("bigdata/p_zhixinginfo", "被执行人")):
        block = _zblock(zh, api)
        if block and str(block.get("返回码")) == "200" and _ztotal(zh, api) == 0:
            zero.append(label)
    if zero:
        add("合规情况", "%s 均 0 条（返回码 200，非获取失败）；行政处罚不在本接口口径内，另查企查查/信用中国"
            % "、".join(zero), "bigdata/p_dishonest" if "失信被执行人" in zero else "bigdata/p_zhixinginfo",
            "失信列表/被执行人：总数为 0 且返回码 200")

    api = "bigdata/p_regcyright"
    rows = _zrecs(zh, api)
    if rows or _ztotal(zh, api):
        parts = ["软件著作权 %d 条%s" % (_ztotal(zh, api), _cap(zh, api))]
        tm_total = _ztotal(zh, "bigdata/p_tm")
        if tm_total:
            parts.append("商标 %d 件%s" % (tm_total, _cap(zh, "bigdata/p_tm")))
        # 专利数在「核心专利数量」单列，这里不重复
        sample = [r for r in rows if _zs(zh, api, r, "全称") != "—"][:5]
        text = "、".join(parts)
        if sample:
            text += "；软著例：%s" % "、".join(_zs(zh, api, r, "全称") for r in sample)
        add("知识产权", text, api, "软件著作权列表：总数=%d，字段 全称/登记号/批准时间" % _ztotal(zh, api))

    api = "bigdata/p_patent"
    rows = _zrecs(zh, api)
    if rows:
        kinds = collections.Counter(v for v in (_zs(zh, api, r, "专利类型") for r in rows)
                                   if v not in ("—", ""))
        text = "专利 %d 条%s" % (_ztotal(zh, api), _cap(zh, api))
        if kinds:
            text += "（%s）" % "、".join("%s %d" % (k, v) for k, v in kinds.most_common())
        add("核心专利数量", text, api, "专利列表：总数=%d，字段 专利类型" % _ztotal(zh, api))
        names = list(collections.OrderedDict.fromkeys(
            "%s（%s，%s）" % (_zs(zh, api, r, "专利名称"), _zs(zh, api, r, "申请日期"),
                             _zs(zh, api, r, "法律状态"))
            for r in rows if _zs(zh, api, r, "专利名称") != "—"))[:8]
        if names:
            add("核心专利", "；".join(names), api, "专利列表：字段 专利名称/申请日期/法律状态")

    api = "bigdata/p_APP"
    rows = _zrecs(zh, api)
    if rows:
        apps = ["%s（%s，下载 %s，评论 %s）" % (_zs(zh, api, r, "app名称"), _zs(zh, api, r, "类别"),
                                              _zs(zh, api, r, "下载量"), _zs(zh, api, r, "评论数"))
                for r in rows if _zs(zh, api, r, "app名称") != "—"]
        if apps:
            add("主力产品/服务清单", "；".join(apps), api,
                "APP信息：字段 app名称/类别/下载量/评论数")
            add("产品用户规模", "；".join("%s 下载 %s、评论 %s" % (_zs(zh, api, r, "app名称"),
                                                            _zs(zh, api, r, "下载量"),
                                                            _zs(zh, api, r, "评论数"))
                                     for r in rows if _zs(zh, api, r, "app名称") != "—"), api,
                "APP信息：下载量/评论数（应用商店口径，非注册用户）")

    return out


def _source_excerpt(zh, api):
    """来源摘录：接口中文名 + 该接口真实的中文字段名 + 总数；0 条时注明返回码，
    避免把「接口有返回、只是没记录」读成「取不到」。"""
    block = _zblock(zh, api)
    names = _api_zh_fields(zh, api)
    text = "%s（%s）" % (block.get("接口名") or api, api)
    if names:
        text += "：中文字段 %s%s" % ("、".join(names[:12]), "…" if len(names) > 12 else "")
    text += "；总数=%d" % _ztotal(zh, api)
    if not names:
        text += "（返回 %s 条，返回码 %s）" % (block.get("本页条数", 0), block.get("返回码"))
    return text


def refresh_card_sources(card_path, zh):
    """把卡片里所有 cninfo-api 来源行的摘录重算成中文字段名版本（覆盖早期「接口 字段」写法）。"""
    if not (card_path and zh and os.path.exists(card_path)):
        return 0
    done = 0
    for api in (zh.get("接口") or {}):
        text = _source_excerpt(zh, api)
        with io.open(card_path, encoding="utf-8") as fh:
            rows = [line for line in fh.read().split("\n")
                    if line.startswith("| [S") and "| cninfo-api |" in line]
        for line in rows:
            sid = line.strip().split("|")[1].strip().strip("[]")
            if api in line and refresh_source_excerpt(card_path, sid, api, text):
                done += 1
    return done


def _short_names():
    """{全称: 简称}，取自 config/友商清单.yaml（只读）。"""
    path = os.path.join(CONFIG, "友商清单.yaml")
    out = {}
    if not os.path.exists(path):
        return out
    try:
        import yaml
        with io.open(path, encoding="utf-8") as fh:
            for item in (yaml.safe_load(fh) or {}).get("companies") or []:
                if item.get("full"):
                    out[item["full"]] = item.get("short") or ""
    except Exception:
        return {}
    return out


def _cards_by_company():
    """{企业全称: 卡片路径}。先按 front matter 的 company 精确对齐，再用友商清单的
    简称对齐文件名（个别卡 company 写的是简称，如「容联」）——不猜不存在的文件。"""
    card_dir = os.path.join(ROOT, "output", "情报卡")
    if not os.path.isdir(card_dir):
        return {}
    by_company, by_stem = {}, {}
    for name in sorted(os.listdir(card_dir)):
        if not name.endswith(".md"):
            continue
        path = os.path.join(card_dir, name)
        by_stem[os.path.splitext(name)[0]] = path
        try:
            with io.open(path, encoding="utf-8") as fh:
                head = fh.read(3000)
        except OSError:
            continue
        m = re.search(r'^company:\s*"?(.+?)"?\s*$', head, re.M)
        if m:
            by_company[m.group(1)] = path
    out = {}
    for full, short in _short_names().items():
        card = by_company.get(full) or by_stem.get(short) or by_company.get(short)
        if card:
            out[full] = card
    return out


def write_card(card_path, target, dry=False):
    """把一家企业的 `中文数据.json`（中文字段名）落进情报卡。
    `dry=True` 只打印将要写的字段，不落盘。返回 (写入数, 跳过清单)。"""
    zh = load_zh(target)
    if not zh:
        raise RuntimeError("没有 中文数据.json：先 cninfo.py collect 或 cninfo.py zh（%s）" % target)
    import fieldmap
    index = fieldmap.card_index(card_path)
    if not index:
        raise RuntimeError("卡片不存在或无法解析字段（先 card.py init）：%s" % card_path)
    raw_payload = card_payload_zh(zh)
    # 字段合并后多条数据可能落到同一卡片字段：按字段 ID 合并成一个值（来源取全部参与接口）
    rows = [dict(field=f, value=v, api=a, conf=c, excerpt=e) for f, v, a, c, e in raw_payload]
    merged, missing = fieldmap.merge_rows(rows, index)
    payload = raw_payload

    # 来源按接口聚合：同一接口的多个字段共用一行来源；摘录直接列该接口真实出现的中文字段名
    excerpt_of = {}
    for _field, _value, api, _conf, _excerpt in payload:
        if api not in excerpt_of:
            excerpt_of[api] = _source_excerpt(zh, api)

    written, unchanged = 0, 0
    skipped = ["%s（卡片无此字段）" % name for name in missing]
    text = io.open(card_path, encoding="utf-8").read() if os.path.exists(card_path) else ""
    tag = (re.search(r'^scope_tag: "(.*)"$', text, re.M) or [None, ""])[1]
    for row in merged:
        fid, field, value, conf = row["fid"], row["field"], row["value"], row["conf"]
        if os.path.exists(card_path):               # 每个字段前重读：卡片可能正被别的采集进程写
            text = io.open(card_path, encoding="utf-8").read()
        ok_, why = fieldmap.may_write(text, fid, "cninfo-api")
        if not ok_:
            skipped.append("%s（保留现值：%s）" % (field, why))
            continue
        if dry:
            print("   %-30s %s" % (field, value[:90]))
            written += 1
            continue
        mine = []
        try:
            for part in row["parts"]:
                api = part["api"]
                url = _zblock(zh, api).get("请求") or api_url(api, {})
                s_ = register_source(card_path, url, excerpt_of.get(api) or part["excerpt"] or part["field"])
                refresh_source_excerpt(card_path, s_, api, excerpt_of.get(api) or part["excerpt"] or part["field"])
                if s_ not in mine:
                    mine.append(s_)
        except RuntimeError as exc:
            skipped.append("%s（来源登记失败：%s）" % (field, exc))
            continue
        src = ",".join(mine)
        current = card_current_value(text, fid)
        if current in (value, value + ("〔%s〕" % tag if tag else "")):
            unchanged += 1          # 值没变就不重复 set（保持重跑幂等、不刷日志）
            continue
        rc, out, err = run_card(["set", card_path, fid, "--value", value, "--src", src,
                                 "--conf", str(conf), "--status", "已验证",
                                 "--note", "巨潮中文字段名落卡"])
        if rc != 0:
            skipped.append("%s（%s）" % (field, (err or out)[:160]))
            continue
        print("   ✓ %-28s [%s] %s" % (field, src, value[:60]))
        written += 1
    if not dry:
        rc, out, err = run_card(["sync", card_path])
        print("   → 写卡 %d 个字段（%d 个值未变跳过）；sync %s"
              % (written, unchanged, "ok" if rc == 0 else (err or out)[:200]))
    return written, skipped


def cmd_card(argv):
    """离线落卡：读 `process/cninfo/<全称>/中文数据.json`（中文字段名），写进 `output/情报卡/`。
    不联网、不计费；字段值、来源 URL、摘录里的字段名全部来自中文版，不认英文键。"""
    only = _arg(argv, "--company", "-c")
    forced = _arg(argv, "--card")
    dry = "--dry-run" in argv
    cards = _cards_by_company()
    items = []
    for name in sorted(os.listdir(PROCESS)):
        target = os.path.join(PROCESS, name)
        if os.path.isdir(target) and os.path.exists(os.path.join(target, ZH_FILE)):
            items.append((name, target))
    if not items:
        print("process/cninfo 下没有 中文数据.json：先 cninfo.py collect（或 zh 重渲染）")
        return 1
    if only:
        items = [(n, t) for n, t in items
                 if only in (n, os.path.splitext(os.path.basename(cards.get(n) or ""))[0])]
    if not items:
        print("没有匹配的企业：%s" % only)
        return 1
    total = 0
    for name, target in items:
        card = forced or cards.get(name)
        if not card:
            print("   ! %s 没有对应卡片：output/情报卡/ 下没有 company=%s 的卡" % (name, name))
            continue
        print("== %s → %s%s" % (name, os.path.relpath(card, ROOT), "（dry-run）" if dry else ""))
        try:
            written, skipped = write_card(card, target, dry=dry)
        except RuntimeError as exc:
            print("   ! %s" % exc)
            continue
        total += written
        if not dry:
            refreshed = refresh_card_sources(card, load_zh(target) or {})
            if refreshed:
                print("   → 来源摘录重算 %d 行（中文字段名）" % refreshed)
        for item in skipped:
            print("   – 跳过 %s" % item)
    print("%s %d 个字段" % ("计划写入" if dry else "共写入", total))
    return 0


def _arg(argv, *names):
    for idx, item in enumerate(argv):
        if item in names and idx + 1 < len(argv):
            return argv[idx + 1]
    return ""


def main(argv):
    command = argv[0] if argv else "check"
    handlers = {"check": cmd_check, "apis": cmd_apis, "doc": cmd_doc, "probe": cmd_probe,
                "collect": cmd_collect, "src": cmd_src, "dict": cmd_dict, "zh": cmd_zh,
                "columns": cmd_columns, "card": cmd_card}
    if command in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if any(x in ("-h", "--help") for x in argv[1:]):
        # 子命令不解析 --help；以前会被当成无参数直接执行（collect 即对全部友商联网采集并计费）
        print(__doc__)
        return 0
    handler = handlers.get(command)
    if not handler:
        print("未知子命令 %s；可用：%s" % (command, " / ".join(sorted(handlers))))
        return 1
    try:
        return handler(argv[1:])
    except RuntimeError as exc:
        sys.stderr.write("错误：%s\n" % redact(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
