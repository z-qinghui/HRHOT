#!/usr/bin/env python3
"""由 config/竞对信息采集字段.yaml 生成 template/友商情报卡模板.md。字段增删后重跑，再用 card.py upgrade 同步旧卡。"""
import os
import sys
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import card as C

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
FIELD_FILE = os.path.join(ROOT, "config", "竞对信息采集字段.yaml")
TEMPLATE_FILE = os.path.join(ROOT, "template", "友商情报卡模板.md")

d = yaml.safe_load(open(FIELD_FILE, encoding="utf-8"))
NUM = "①②③④⑤⑥⑦⑧⑨⑩"
o = []
w = o.append
A = lambda k, v="…": f"<!--auto:{k}-->{v}<!--/auto-->"
total = d["stats"]["fields"]
# 第 0 层「分析项覆盖」块：行名取自字段表的 analysis 元数据（与 config/字段口径.yaml 同源），不手写
ANAS = [a for c in d["categories"] for g in c["groups"] for a in (g.get("analysis") or [])]
A_BLOCK = "\n".join(
    ["<!-- summary:A:ANALYSIS -->",
     "### 分析项覆盖（%d 项判断，依据均为已采字段）" % len(ANAS),
     "",
     "| 分析项 | 一句话结论 | 依据字段 |",
     "| --- | --- | --- |"]
    + ["| %s | {{一句话结论}} | [F:C1-G1-F01](#c1-g1-f01) |" % a["name"] for a in ANAS]
    + ["<!-- /summary -->"])

w(f"""---
card_id: "{{{{card_id}}}}"
company: "{{{{company}}}}"
template_version: "{d['schema_version']}"
created: "{{{{created}}}}"
created_seal: ""
updated: "{{{{updated}}}}"
content_hash: ""
entity: "{{{{entity}}}}"
listed: "{{{{listed}}}}"
scope_tag: "{{{{scope_tag}}}}"
---

# 🏢 友商情报卡 · {{{{company}}}}

> **卡片 ID**：`{{{{card_id}}}}` ｜ **创建日期**：{A('created')}（固定不变） ｜ **更新日期**：{A('updated')}（任意内容变更即更新） ｜ **整体完成度**（应采口径 ｜ 全量口径）：{A('done:ALL')}
>
> **主体口径**：{{{{entity_line}}}}
>
> {A('stale')}

---

## 第 0 层 · 一页结论（先看这里）

<!-- summary:T:TOP -->
- **一句话判断**：{{{{一句话说清该友商是谁、强在哪、对我们意味着什么}}}}
- **威胁等级**：{{{{高 / 中 / 低}}}}（依据：{{{{1 句}}}}）
- **建议动作**：{{{{跟进 / 对标 / 预警 / 无需动作}}}}
<!-- /summary -->

<!-- summary:K:TOP -->
- **关键事实 1**：{{{{结论}}}} → [F:C1-G1-F01](#c1-g1-f01)
- **关键事实 2**：{{{{结论}}}} → [F:C1-G1-F01](#c1-g1-f01)
- **关键事实 3**：{{{{结论}}}} → [F:C1-G1-F01](#c1-g1-f01)
<!-- /summary -->

{A_BLOCK}

### 五大维度采集情况

{A('overview', '…')}

---

## 阅读说明

- **状态**：⬜ 待采 ｜ 🟨 已采未验 ｜ ✅ 已验证 ｜ ⚠️ 存疑 ｜ ➖ 无值（值里写明原因：公开不可得 / 对本主体不适用 / 已查无此项 / 渠道未执行）。
- **置信度**：5 法定披露 ｜ 4 权威库或官方一手 ｜ 3 行业媒体、公开招聘 ｜ 2 匿名口碑、二手转述 ｜ 1 单条传闻。以「🔸低置信」开头的值来自口碑或匿名来源，引用时须说明。
- **来源引用**：`[S1]`、`[S2]` 对应文末「来源登记表」里的具体页面或接口。
- **主体口径标注**：值后带〔母公司口径〕等标注的，数据属于卡头「主体口径」所述的法人主体，而非业务线本身。
- **完成度**：两个口径并列——①应采口径 = 已采 ÷ 应采，应采扣除「公开不可得 / 对本主体不适用」的 ➖；②全量口径 = 已采 ÷ 该维度全量字段数（C1~C5 为 40/24/21/33/47，合计 165），分母固定，用于跨卡比较。「五大维度采集情况」表两列并列。
- **字段标题**：字段 ID · 优先级 · 可得性（该字段靠什么渠道拿到）。各字段的主备信源与取数口径见 `config/竞对信息采集字段.yaml`。

---
""")

for i, c in enumerate(d["categories"], 1):
    n = sum(len(g["fields"]) for g in c["groups"])
    w(f'<a id="c{i}"></a>\n\n## {NUM[i-1]} {c["name"]}\n')
    w(f"完成度 {A(f'done:C{i}')} ｜ 最近核验 {A(f'last:C{i}')}\n")
    for j, g in enumerate(c["groups"], 1):
        w(f'### {i}.{j} {g["name"]}\n')
        for k, f in enumerate(g["fields"], 1):
            fid = f["id"]
            assert fid == f"C{i}-G{j}-F{k:02d}", fid
            w(f'<a id="{fid.lower()}"></a>\n<!-- field:{fid} -->')
            w(C.heading(f) + "\n")
            w("| 值 | 来源引用 | 置信度 | 状态 | 核验日期 |")
            w("| --- | --- | :-: | :-: | :-: |")
            w("| {{值}} | | | ⬜ 待采 | |\n")
            w("<!-- /field -->\n")
        w("---\n")

w("""## 📚 来源登记表

> 每个 `[S#]` 必须在此登记；`card.py src` 追加，自动分配编号。
> **情报来源**用 `card.py src <卡> --intel <情报id>`：自动填「情报ID + 标题 + 原文 URL」，并把该情报置为「已引用」；未复核（待复核/已驳回）的情报不能引用。
> **API 来源**（企查查 / 巨潮）不建情报，直接登记 `--id qcc|cninfo-api --url <接口 URL 含查询词> --excerpt <接口名>`，情报ID 记 `—`。

| 标识 | 情报ID | 信源（信源表 id） | 标题/摘录 | 具体页面 URL（含查询词） | 访问日期 |
| --- | --- | --- | --- | --- | --- |
<!-- sources:end -->

## 🔄 更新记录

> 每次 `card.py set` 自动追加一行，记录该字段更新前后的完整值；只改状态/置信度/来源时两列相同，变化写在「变更说明」。

| 日期 | 字段 ID | 变更说明 | 更新前值 | 更新后值 | 操作人 |
| --- | --- | --- | --- | --- | --- |
<!-- log:end -->
""")
open(TEMPLATE_FILE, "w", encoding="utf-8").write("\n".join(o))
print("ok", total, "->", TEMPLATE_FILE)
