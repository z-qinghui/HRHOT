#!/usr/bin/env python3
"""由 config/竞对信息采集字段.yaml 生成 template/友商情报卡模板.md。字段增删后重跑，再用 card.py upgrade 同步旧卡。"""
import os
import yaml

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

w(f"""---
card_id: "{{{{card_id}}}}"
company: "{{{{company}}}}"
template_version: "{d['schema_version']}"
created: "{{{{created}}}}"
created_seal: ""
updated: "{{{{updated}}}}"
content_hash: ""
---

# 🏢 友商情报卡 · {{{{company}}}}

> **卡片 ID**：`{{{{card_id}}}}` ｜ **创建日期**：{A('created')}（固定不变） ｜ **更新日期**：{A('updated')}（任意内容变更即更新） ｜ **整体完成度**（已采集/目标字段=占比）：{A('done:ALL')}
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

### 五大维度速览（自动生成，勿手改）

{A('overview', '…')}

---

## 填写与更新规范

- **字段独立**：每个字段是独立区块，字段区块两端的 `field` 注释为机器定位标识，不要改动。**更新字段用 `card.py set`，不要手改区块**。
- **字段 ID**：`C{{维度}}-G{{分组}}-F{{序号}}`，按模板顺序编号；字段改名不改 ID。
- **引用标识**：值后用 `[S1]`、`[S2]` 对应文末「来源登记表」。情报来源用 `card.py src --intel <情报id>`（登记情报ID+标题+原文URL）；API 来源用 `--id qcc|cninfo-api --url <接口URL含查询词>` 直接登记。
- **状态**：⬜ 待采 ｜ 🟨 已采未验 ｜ ✅ 已验证（须有来源登记）｜ ⚠️ 存疑 ｜ ➖ 不适用。
- **置信度**：5 法定披露 ｜ 4 权威库/官方一手 ｜ 3 行业媒体/公开招聘 ｜ 2 二手转述 ｜ 1 传闻。
- **核验日期**：该字段最近一次核验日期；卡片级日期只看头部「创建/更新日期」。
- **总结块**（带 `summary` 注释的引用块）：记录了所依据内容的指纹。依据变化后自动标 ⚠️ 待刷新，用 `card.py stale` 取材料重写，再 `card.py seal` 封印。
- **优先级**：`高` 必采，`中` 按需。

---
""")

for i, c in enumerate(d["categories"], 1):
    n = sum(len(g["fields"]) for g in c["groups"])
    w(f'<a id="c{i}"></a>\n\n## {NUM[i-1]} {c["name"]}\n')
    w(f"完成度 {A(f'done:C{i}')} ｜ 最近核验 {A(f'last:C{i}')}\n")
    w(f"<!-- summary:C:C{i} -->\n> **维度结论**：{{{{1–2 句概括本维度核心判断，第一句将用于顶部速览}}}}\n<!-- /summary -->\n")
    for j, g in enumerate(c["groups"], 1):
        w(f'### {i}.{j} {g["name"]}\n')
        w(f"<!-- summary:G:C{i}-G{j} -->\n> **分组要点**：{{{{2–3 条要点，注明依据的字段 ID}}}}\n<!-- /summary -->\n")
        for k, f in enumerate(g["fields"], 1):
            fid = f"C{i}-G{j}-F{k:02d}"
            ch = "、".join(
                f"[{x['name']}]({x['url']})" if x.get("url") else x["name"]
                for x in f.get("channels", [])
            ) or "—"
            w(f'<a id="{fid.lower()}"></a>\n<!-- field:{fid} -->')
            w(f"#### `{fid}` {f['name']} · `{f['priority']}`\n")
            w("| 值 | 来源引用 | 置信度 | 状态 | 核验日期 |")
            w("| --- | --- | :-: | :-: | :-: |")
            w("| {{值}} | | | ⬜ 待采 | |\n")
            w(f"<sub>推荐信源：{ch} ｜ 历史：—</sub>\n")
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

| 日期 | 字段 ID | 变更说明 | 操作人 |
| --- | --- | --- | --- |
<!-- log:end -->
""")
open(TEMPLATE_FILE, "w", encoding="utf-8").write("\n".join(o))
print("ok", total, "->", TEMPLATE_FILE)
