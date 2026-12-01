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
    python3 tools/cninfo.py src --api stock/p_stock2107 \
            --param scode=300380 [--card output/情报卡/安硕技术.md]  登记接口粒度的来源 URL

退出码
    0 成功 / 1 配置或网络错误 / 2 需要人看一眼（如 401 未授权、未订购该接口）
"""
from __future__ import print_function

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

    print("\n数据接口鉴权（真实调用 p_gsinfo_batch，1 次计费）")
    url = "%s/bigdata/p_gsinfo_batch?%s" % (
        BASE, urllib.parse.urlencode({"access_token": token, "fullname": "北京容联易通信息技术有限公司"}))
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
    print("  ✓ 鉴权通过（resultcode=200）")
    print(skeleton(payload, 1))
    keys = set()
    for item in (payload.get("records") or [])[:1]:
        keys = set(item.keys()) if isinstance(item, dict) else set()
    print("\n  cid 字段：%s" % ("有 → %s" % [k for k in keys if "cid" in k.lower()]
                                if any("cid" in k.lower() for k in keys) else "本接口未回传 cid（B 组需另找入口）"))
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
    clean = {k: v for k, v in (params or {}).items()
             if k != "access_token" and v not in (None, "")}
    q = urllib.parse.urlencode(clean)
    return "%s/%s%s" % (BASE, api, ("?" + q) if q else "")


def write_report(company, kind, scode, meta, results, calls=None):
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
    env = load_env()
    token = env.get("CNINFO_ACCESS_TOKEN", "")
    if not token:
        print("config/.env 缺 CNINFO_ACCESS_TOKEN")
        return 1
    os.environ["_CNINFO_TOKEN_FOR_REDACT"] = token
    try:
        index = load_seccode_index(token)
    except RuntimeError as exc:
        print("✗ %s" % redact(exc))
        return 2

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
        if not scode:
            try:
                cid, cid_name = resolve_cid(full, token, aliases)
            except RuntimeError as exc:
                print("   ! cid 反查失败：%s" % redact(exc))
            if cid:
                print("   → 融资库反查到 cid=%s（%s）" % (cid, cid_name))
                apis += CID_APIS
            else:
                print("   ! 融资库未命中 cid，跳过 %d 个 cid 依赖接口" % len(CID_APIS))
        print("== %s（%s）→ %s" % (short, full, "上市轨 " + scode if scode else "非上市轨"))
        target = os.path.join(out_root, full)
        if not os.path.isdir(target):
            os.makedirs(target)
        results = []
        calls = []
        token_dead = False
        for api, label in apis:
            params = _params_for(api, full, scode, cid)
            calls.append((api, params))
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
        if ok_any:
            report = write_report(full, kind, scode, meta or {}, results, calls)
            with io.open(os.path.join(target, "采集结果.md"), "w", encoding="utf-8") as fh:
                fh.write(report)
        else:
            print("   ! 本次无任何成功调用，保留上一次的 采集结果.md 不动")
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


def _arg(argv, *names):
    for idx, item in enumerate(argv):
        if item in names and idx + 1 < len(argv):
            return argv[idx + 1]
    return ""


def main(argv):
    command = argv[0] if argv else "check"
    handlers = {"check": cmd_check, "apis": cmd_apis, "doc": cmd_doc, "probe": cmd_probe,
                "collect": cmd_collect, "src": cmd_src}
    if command in ("-h", "--help", "help"):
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
