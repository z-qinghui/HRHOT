#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把友商清单里的简称/全称，解析成「调研实际命中的主体」，写到 process/entities.yaml。

为什么单独做这一步
    友商清单是主数据，不随调研结果改动。但调研会发现清单里的全称并不总是现行主体：
    例如「云学堂信息科技（江苏）有限公司」查不到，实际主体是更名后的「绚星智慧科技有限公司」。
    解析结果记在 process/entities.yaml（产物，可随时重算），生成情报卡、采集、官网定位都读它，
    读不到再回落到友商清单的 full。

解析顺序（每家一次）
    1. 企查查 get_company_registration_info 直接按 full 查：命中且名称一致 → 沿用 full；
    2. 否则取企查查返回的「企业名称」（企查查会跳转到现行主体）；
    3. 再不行，用巨潮融资库按 key 反查（简称、品牌名）；
    4. 都不行 → status=unresolved，留空，由人处理，不猜。

用法
    python3 tools/resolve_entities.py            # 解析全部并写 process/entities.yaml
    python3 tools/resolve_entities.py --company 云学堂
"""
from __future__ import print_function

import argparse
import io
import json
import os
import subprocess
import sys
import time

try:
    import yaml
except ImportError:
    sys.exit("缺少 PyYAML：pip3 install pyyaml")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONFIG = os.path.join(ROOT, "config")
PROCESS = os.path.join(ROOT, "process")
OUT_FILE = os.path.join(PROCESS, "entities.yaml")


def load_companies():
    with io.open(os.path.join(CONFIG, "友商清单.yaml"), encoding="utf-8") as fh:
        return (yaml.safe_load(fh) or {}).get("companies") or []


def qcc_registration(name):
    """调企查查工商登记，返回 (企业名称, 原始 dict)；失败返回 (None, None)。"""
    cmd = [sys.executable, os.path.join(HERE, "qcc.py"), "raw", "--company", name,
           "--server", "company", "--tool", "get_company_registration_info",
           "--param", "searchKey=" + name]
    try:
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True, timeout=90).stdout
    except Exception:
        return None, None
    path = os.path.join(PROCESS, "qcc", name, "company__get_company_registration_info.json")
    if not os.path.exists(path):
        return None, None
    with io.open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return data.get("企业名称"), data


def official_site(name):
    """企查查联系方式里「是否是官网=是」的网址。"""
    cmd = [sys.executable, os.path.join(HERE, "qcc.py"), "raw", "--company", name,
           "--server", "company", "--tool", "get_contact_info", "--param", "searchKey=" + name]
    try:
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=90)
    except Exception:
        return None
    path = os.path.join(PROCESS, "qcc", name, "company__get_contact_info.json")
    if not os.path.exists(path):
        return None
    with io.open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    for item in (data.get("联系方式信息") or {}).get("网址", []) if isinstance(
            data.get("联系方式信息"), dict) else []:
        if item.get("是否是官网") == "是":
            return item.get("网址")
    # 兼容扁平结构
    found = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("是否是官网") == "是" and o.get("网址"):
                found.append(o["网址"])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(data)
    return found[0] if found else None


def resolve_one(item):
    short, full = item.get("short"), item.get("full")
    rec = {"short": short, "list_full": full, "resolved_full": None,
           "status": "unresolved", "via": None, "official_site": None, "note": ""}

    name, _ = qcc_registration(full)
    if name and name == full:
        rec.update(resolved_full=full, status="same", via="企查查工商登记")
    elif name:
        rec.update(resolved_full=name, status="renamed", via="企查查工商登记（返回现行主体）",
                   note="友商清单全称与企查查现行主体不同，卡片使用现行主体")
    if not rec["resolved_full"]:
        # 巨潮融资库：以简称为 key 反查
        sys.path.insert(0, HERE)
        try:
            import cninfo
            env = cninfo.load_env()
            token = env.get("CNINFO_ACCESS_TOKEN")
            if token:
                for key in (short, full):
                    payload = cninfo._api_get("bigdata/p_financinghistory",
                                              {"key": key, "page": 1, "rows": 10}, token)
                    lst, total = cninfo.unwrap(payload)
                    names = [r.get("fullname") for r in lst if r.get("fullname")]
                    if names:
                        rec.update(resolved_full=names[0], status="renamed",
                                   via="巨潮融资库 key=%s" % key,
                                   note="仅一条旁证，建议人工确认")
                        break
                    time.sleep(0.8)
        except Exception as exc:  # 巨潮 token 过期等不应阻断
            rec["note"] = "巨潮反查失败：%s" % str(exc)[:60]
    if rec["resolved_full"]:
        rec["official_site"] = official_site(rec["resolved_full"])
    return rec


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--company", help="只解析某一家（简称或全称）")
    args = ap.parse_args()

    companies = load_companies()
    if args.company:
        companies = [c for c in companies if args.company in (c.get("short"), c.get("full"))]
        if not companies:
            sys.exit("友商清单里没有：%s" % args.company)

    old = {}
    if os.path.exists(OUT_FILE):
        with io.open(OUT_FILE, encoding="utf-8") as fh:
            old = {e["short"]: e for e in (yaml.safe_load(fh) or {}).get("entities", [])}

    for item in companies:
        print("解析 %s（%s）…" % (item["short"], item["full"]))
        rec = resolve_one(item)
        old[item["short"]] = rec
        print("  → %s | %s | 官网 %s" % (rec["status"], rec["resolved_full"], rec["official_site"]))
        time.sleep(1.5)

    ordered = [old[c["short"]] for c in load_companies() if c["short"] in old]
    if not os.path.isdir(PROCESS):
        os.makedirs(PROCESS)
    with io.open(OUT_FILE, "w", encoding="utf-8") as fh:
        fh.write("# 调研解析出的友商主体（产物，由 tools/resolve_entities.py 生成，勿手改；友商清单不受影响）\n")
        fh.write(yaml.safe_dump({"schema_version": 1, "updated_at": time.strftime("%Y-%m-%d"),
                                 "entities": ordered}, allow_unicode=True, sort_keys=False))
    print("已写 %s" % OUT_FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
