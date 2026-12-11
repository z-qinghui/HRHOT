# AGENT.md — 友商情报采集 Agent 执行手册

> Agent 在本仓库工作的**执行契约**：做什么、按什么顺序、跑哪条命令、怎么算通过。
> 人读的总览在 [README.md](README.md)；专题细节在 `docs/`（本文件只引用、不复制）。
> 判定标准：结果以落盘文件为准（`output/情报卡/`、`output/情报库/`、`process/`、`config/`），不以聊天里的描述为准。

## 1. 业务目标

从公开互联网信息（官方 API、免登录网页、登录态浏览器）获取**有效**的友商情报——有效的判据是：这条信息能填进情报卡的某个字段。
事件类信息先进**情报库**（带复核状态），稳定属性直接落**情报卡**；卡片上每个值都能通过 `[S#]` 回到具体来源。
最终产出：可信度高（来源、置信度、口径都写明）、字段齐全（每个应采字段有值或写明为什么没有）的情报卡。

## 2. 必读清单

| # | 读什么 | 为什么 |
|---|---|---|
| 1 | `README.md` 一~五节 | 交付物、可得性、T0/增量、情报库流转、人机分工 |
| 2 | `config/友商清单.yaml` | 每家的法人主体、是否上市、主体口径标注（`scope_tag`） |
| 3 | `config/字段口径.yaml` | 字段的唯一人工入口：合并、分析项、可得性、主/备信源、取数口径 |
| 4 | `config/采集节奏.yaml` | T0 步骤（B1~B10）与验收、采集时间窗口（full / 1m / 6m）；项目不设定时任务 |
| 5 | `docs/T0执行手册.md` | **采集落卡的操作规范**（取数方式、落卡命令、四类「没有值」、不许做的事） |
| 6 | 按任务：`docs/信源维护.md`、`docs/企查查API.md`、`docs/巨潮API.md`、`docs/巨潮接口清单.md` | 改信源表、调 API 时再读 |

`config/竞对信息采集字段.yaml`、`template/友商情报卡模板.md`、信源表的 `coverage/role/stats` 是**生成物，禁手改**。

## 3. 命令速查

### 3.1 配置生成与校验

| 目的 | 命令 | 通过标准 |
|---|---|---|
| 生成字段表（叠加字段口径）并反写信源表 coverage/role/stats | `python3 tools/csv_to_yaml.py` | 5 类 / 20 组 / 165 采集字段 + 7 分析项；口径有问题会列出并拒绝生成 |
| 校验信源表 ↔ 字段表 | `python3 tools/validate_sources.py --check` | `0 error / 0 warning` |
| 生成卡片模板 | `python3 tools/gen_intel_card.py` | `ok 165` |
| 校验采集节奏 | `python3 tools/validate_cadence.py` | 0 error；3 个窗口、10 步覆盖 165 字段、无定时任务配置 |

### 3.2 T0 采集（全量 / 增量）

| 目的 | 命令 | 说明 |
|---|---|---|
| 建卡 | `python3 tools/card.py init <简称>` | 抬头/主体口径取自友商清单；`X` 级字段预置 ➖ |
| 分步工作清单 | `python3 tools/baseline.py plan <简称> [--window full\|1m\|6m]` | 每步涉及的字段（待采 / 补采 / 复核）、主/备信源、口径、**时间范围**；缺省 `full` |
| 窗口起止日期 | `python3 tools/window.py` | 三个窗口各类内容今天对应的日期范围 |
| 待采清单 | `python3 tools/card.py gaps <卡> [--avail SW] [--strict]` | `--strict`：仍有待采则退出码 1 |
| 验收报告 | `python3 tools/baseline.py report [<简称>…] [--write]` | 任一卡仍有 ⬜ 待采 → 退出码 1；`--write` 落 `process/baseline/` |

### 3.3 API 采集

| 目的 | 命令 | 说明 |
|---|---|---|
| 企查查校验 | `python3 tools/qcc.py check` | 凭证长期有效，按调用计费 |
| 企查查采集并写卡 | `python3 tools/qcc.py collect --company <法人全称> [--reuse] --write-card output/情报卡/<简称>.md` | 原始 JSON 落 `process/qcc/<全称>/`；`--reuse` 复用已落盘 JSON 不重复计费 |
| 巨潮校验 | `python3 tools/cninfo.py check` | **token 2 小时过期**；`405` → 停手，引导人工更新，不绕过 |
| 巨潮采集并写卡 | `python3 tools/cninfo.py collect --company <简称> --write-card` / 离线 `cninfo.py card [--company …] [--dry-run]` | 详见 `docs/巨潮API.md`；不购买包时长（`415` 如实报缺） |

两个脚本写卡时：旧字段名自动解析到合并后的字段；多条数据落同一字段会合并成一个值；
字段已有值时按「字段口径第一主信源」仲裁，含情报/网页来源的值 API 不自动覆盖（打印「保留现值」，需人工合并）。

### 3.4 浏览器取数

| 目的 | 命令 | 说明 |
|---|---|---|
| 读一个页面（含登录态站点） | `python3 tools/cdp.py get '<url>' [--scroll N] [--links] [--js …] [--max N]` | 经 CDP Proxy 操作**用户正在用的 Chrome**；只读；按站点排队限速；用完自动关 tab |
| 资讯采集 / 页面指纹 | `python3 tools/news_watch.py --window full\|1m\|6m [--company …] [--dry-run]`、`python3 tools/site_watch.py [--company …]` | 人工发起；资讯只收窗口内发布的，进情报库「待复核」；渲染优先 web-access CDP Proxy、未就绪回退 Playwright；渲染失败单列，不当作「没新增」 |
| 信源可用性复核 | `python3 tools/check_sources.py [--write]`、`./tools/run_browser_check.sh [--ids …]` | 报告落 `process/` |

`cdp.py` 退出码：3 = 风控/验证页或当日上限（站点冷却 20 分钟，**停止该站点**、不绕过）；4 = 正文为空（不当作「没有数据」）；5 = 登录墙（只影响本页）。

SEC EDGAR 只走 `python3 tools/sec.py filings <CIK> | get <url>`：身份取自 `config/.env` 的 `SEC_USER_AGENT`（用户本人授权），未配置则拒绝，不编造身份。

### 3.5 情报库

| 目的 | 命令 | 说明 |
|---|---|---|
| 写一条情报 | `python3 tools/intel.py add --title … --summary … --url … --published … --source <信源 name> --company <简称> --field <字段名,…>` | 状态=待复核，落 `output/情报库/<采集日期>/待复核/<标题>.yaml`；URL 去重 |
| 复核 | `python3 tools/intel.py review <id> --status 已入库｜已驳回 --reviewer <人> [--reason 噪音｜同名误报｜字段误判｜日期不可信｜重复｜测试] [--field …]` | 驳回必须带 `--reason`；**文件不移动** |
| 列表 | `python3 tools/intel.py list [--status 待复核] [--company …] [--field …] [--all] [--json]` | 默认不含已驳回 |
| 最新日期 / 查看 / 校验 | `intel.py latest --source …`、`show <id>`、`check` | `check` 0 error |
| 显式归位 | `python3 tools/intel.py repair` | 按当前状态重新分目录；只在用户要求或字段表合并后跑 |

### 3.6 情报卡

| 目的 | 命令 | 说明 |
|---|---|---|
| 登记来源 | `python3 tools/card.py src <卡> --id <信源表 id> --url <具体页面/接口 URL> [--excerpt …]` | 返回 `[S#]`；不登记平台首页 |
| 引用已审核情报 | `python3 tools/card.py src <卡> --intel <情报id>` | 只接受 已入库/已引用；自动置「已引用」 |
| 写字段 | `python3 tools/card.py set <卡> <字段ID> --value … --src S1,S2 --conf 1-5 --status 已验证｜已采未验｜存疑｜不适用` | 置信 1~2 自动加「🔸低置信｜」；`scope_tag` 非空且来源是法人主体类信源时自动加〔标注〕；➖ 必须按四类原因开头 |
| 候选情报 | `python3 tools/card.py candidates <卡> <字段ID>` | 该字段的已审核情报 |
| 总结 | `card.py stale <卡>` → 重写 → `card.py seal <卡> K:TOP`、`seal <卡> A:ANALYSIS`、`seal <卡> T:TOP` | 第 0 层三块：关键事实 K → 分析项覆盖 A → 一页判断 T |
| 重算 / 校验 | `card.py sync <卡>`、`card.py check <卡>` | check 0 error |

**卡片格式约定**（写卡的人看这里，卡片正文只留面向读者的「阅读说明」）：

- 字段区块两端的 `field` 注释是机器定位标识；字段 ID 为 `C{维度}-G{分组}-F{序号}`，字段改名不改 ID。
- 字段标题行（名称 · 优先级 · 可得性全称）每次 `sync` 按字段表重写；主备信源与取数口径只在 `config/字段口径.yaml` 维护，不写进卡片，查某字段去哪采用 `card.py gaps` 或字段表。
- 字段区块里只在值被改写过时才有一行「历史：旧值…」，由 `card.py set` 自动追加。
- 文末「更新记录」六列：日期、字段 ID、变更说明、更新前值、更新后值、操作人，由 `card.py set` 自动追加完整值；只改状态/置信度/来源时两列相同，变化写进变更说明。
- 核验日期是该字段最近一次核验日期；卡片级日期只看头部「创建/更新日期」。
- 总结块记录所依据内容的指纹：依据变化后自动标「待刷新」，`stale` 取材料重写，`seal` 封印。总结只有顶部「第 0 层」三块：K:TOP 关键事实、A:ANALYSIS 分析项覆盖（7 行表，行名来自字段表）、T:TOP 一页判断；分组、维度不写总结。
- 完成度双口径：应采口径（`a/应采`，扣除公开不可得/对本主体不适用）用于判断该卡是否闭环；全量口径（`a/该维度全量`，C1~C5 为 40/24/21/33/47、合计 165）分母固定，用于四卡横向比较。两列均由 `sync` 重算，不手改。
- 改了模板里的「阅读说明」后重跑 `gen_intel_card.py`，各卡下次 `sync` 自动跟随。

## 4. 硬约束（违反即返工）

1. **字段的唯一人工入口是 `config/字段口径.yaml`**：字段 ↔ 信源关系（primary/backup）、合并、可得性、口径都在这里；每字段主信源 ≤2、备信源 ≤2。字段表、模板、信源表 coverage 都由脚本生成。
2. **卡片只走 `card.py`**：不手改字段区块与 `<!-- summary -->` 标记；总结重写后必须 `seal`。
3. **值必须可核对**：每个值都能在登记的来源页面/接口上对上。不凭常识、模型记忆或推测填值；不把法定基线（法定婚假/产假等）当公司福利填。
4. **没有值也要闭环**：`➖ 不适用` 的值按四类原因之一开头——`公开不可得` / `对本主体不适用`（不计入应采）｜`已查无此项：查了哪些信源` / `渠道未执行：原因`（仍计入应采）。不留无说明的 ⬜ 待采。
5. **空结果 ≠ 没有数据**：登录失效、验证码、渲染为空、令牌过期都按「渠道未执行」如实写，不静默降级，不拿旧数据凑数。
6. **主观判断不作为字段**：技术壁垒、品牌壁垒、赛道卡位、职场氛围等 11 个原始分析字段不单独成字段，收敛为 7 个分析项，写在卡片第 0 层「分析项覆盖」块（A:ANALYSIS）——每项一句话判断 + 至少 1 个依据字段 ID，只许用已采字段。推断类字段（`I`）值以「推断：」开头并写依据。
7. **置信度按来源定**：5 法定披露 ｜ 4 权威库/官方一手 ｜ 3 行业媒体、招聘 JD ｜ 2 匿名口碑、二手转述 ｜ 1 单条传闻。口碑类上限 2；低置信值允许入卡但必须带「🔸低置信」并写「据 N 条」。
8. **主体口径**：按 `config/友商清单.yaml` 的法人主体取数；`scope_tag` 非空（知鸟＝母公司口径）时，属于法人主体而非业务线的数据必须带〔标注〕。上市状态要把法人主体与集团上市主体分开写。
9. **情报库**：只经 `intel.py add` 写入，新条目一律「待复核」；Agent 不替人把自己采的情报批成「已入库」（除非用户明确授权本轮代审）；卡片引用情报只用 `src --intel`，不手抄标题/URL；状态变化不移动文件。
10. **浏览器是用户本人的登录态**：只走 `tools/cdp.py`。允许**按需**点开帖子/职位详情（`--posts` 取脉脉帖子详情 URL、`--click-text` 点内容条目；先读列表再挑相关的点，每主题 2~3 条，不无脑点）；除此之外只读，不点任何会产生动作的按钮（发送/评论/点赞/关注/沟通/投递）；遇验证码/风控立即停该站点，不绕过；不碰用户已有的 tab。
11. **计费与令牌**：企查查、巨潮按调用计费，能 `--reuse` 就复用；巨潮 token 过期只引导人工更新；不购买包时长。
12. **密钥**只放 `config/.env`（600、已 gitignore）；不打印、不进命令行、不提交。
13. **输出分区**：`output/` 只放交付物；原始响应、快照、日志、报告进 `process/`；文档进 `docs/`；`config/` 只放机读配置。
14. **巨潮原始 JSON 保留英文键**；中文名只进 `中文数据.json`；落卡用 `cninfo.py card`；计数取 `total`，不数本页条数。
15. **不许跳校验**：交付前过 §6。

## 5. 标准工作流

### 5.1 新友商入库 / 全量（`--window full`）

```
0. 友商清单登记：short / full（法人主体）/ brand / listed / scope_tag / entity_note
1. card.py init <简称>                      → X 级字段预置 ➖
2. B1 qcc.py collect --write-card           → 工商/股东/资质/风险（S）
3. B2 cninfo.py check → collect --write-card → 上市轨或非上市轨+cid 组（S；405 先引导人工更新 token）
4. baseline.py plan <简称> --window full    → 按 docs/T0执行手册.md 做 B3~B9（官网深层栏目 / 法定披露 / 资讯与里程碑事件入库 / 招投标与标准 / 招聘快照 / 口碑抽样 / 推断），时间范围以清单为准
5. B10 收口：card.py gaps --strict（0 待采）→ sync → check → stale → 写一页结论与 7 项分析项 → seal K:TOP → seal A:ANALYSIS → seal T:TOP
6. baseline.py report <简称> --write        → 验收通过才算建卡完成
```

多家并行时：一家一个执行者、只改自己的卡；浏览器由 `cdp.py` 全局排队。

### 5.2 增量（`--window 1m` / `6m`）

项目**不设任何定时任务**，增量也是人发起的一轮 T0，步骤与规范同 5.1，只是范围收窄：

```
1. baseline.py plan <简称> --window 1m      → 清单含三类字段：待采 / 补采（上轮渠道未执行）/ 复核（核验日期早于窗口起点）
2. B1 qcc.py collect --write-card；上市主体或需要时 B2 巨潮
3. news_watch.py --window 1m --company <简称> → 窗口内的资讯进情报库「待复核」
4. site_watch.py --company <简称>            → 官网栏目指纹有变化才需要重读
5. 按清单做 B3~B9：带发布日期的内容只取清单里写明的时间范围；复核字段有变化才 set，无变化不动
6. 人工复核情报后事件类字段落卡：card.py candidates → src --intel → set
7. B10 收口：gaps --strict → sync → check → stale（有待刷新才重写一页结论并 seal）→ baseline.py report
```

- 没人发起就不采；不要自己建 cron、systemd timer 或循环脚本。
- 资讯入库的质量关（宁漏勿错）：标题含企业词、有可信发布日期、**发布日期在本轮窗口内**、命中 `config/资讯监测.yaml` 排除规则即丢弃、同 URL 去重。新出现的噪音/同名误报先补排除规则再驳回。
- 窗口外的旧内容不入库、不落卡；全量窗口下里程碑事件（融资/上市/并购/更名等）例外，放宽到 24 个月。

### 5.3 改字段 / 改信源

1. 字段结构改 `input/` 的 CSV；合并、可得性、主备信源、口径改 `config/字段口径.yaml`；信源属性改 `config/采集渠道信源.yaml`（新增信源写 `role` 之外的属性即可，详见 `docs/信源维护.md`）。
2. `python3 tools/csv_to_yaml.py && python3 tools/validate_sources.py --check && python3 tools/gen_intel_card.py`。
3. 字段 ID 变了（合并/重排）→ 迁移已有卡片（做法见 `tools/archive/migrate_cards_v2.py`），再 `intel.py repair` 改写情报库里的旧字段名。只是追加字段 → `card.py upgrade <卡>`。
4. `validate_cadence.py`、四卡 `card.py check`、`intel.py check`。

### 5.4 更新卡片总结

`set` → `stale`（取依据材料与 prompt，提示词真源在 README「总结生成规则与提示词」）→ 按规则重写（只改正文，不改注释标记）→ `seal`（K:TOP → A:ANALYSIS → T:TOP）→ `sync` + `check`。

## 6. 交付前校验关

| 改动类型 | 必跑命令 | 通过标准 |
|---|---|---|
| 字段口径 / 信源表 / CSV | `csv_to_yaml.py` + `validate_sources.py --check` + `gen_intel_card.py` | 0 error / 0 warning |
| 采集节奏 | `validate_cadence.py` | 0 error |
| 情报卡 | `card.py check <卡>`（T0 另加 `gaps --strict`、`baseline.py report`） | 0 error；warning 仅为「总结待刷新」并说明 |
| 情报库 | `intel.py check` | 0 error |
| 工具脚本 | 受影响命令实跑 + `qcc.py selftest` | 无回归 |
| 提交前 | `git status` / `git diff --stat` | 无密钥、无大文件、无生成物手改 |

## 7. 排错索引

- 系统 `python3` 是 3.7.3（PyYAML 装在这里）；不要用 3.8+ 语法（海象、`dict | dict`、`str.removeprefix`）。
- `qcc` CLI 在 `~/.npm-global/bin`，`qcc.py` 会自行补 PATH。
- 企查查网页有登录墙 → 走 API，不抓网页。巨潮 `405` = token 过期；`415` = 未购包时长。
- 「卡片字段与模板不一致」→ 字段表改过但卡没迁移（§5.3）。
- 「提及字段不在字段表」→ 情报库里是合并前的旧字段名，跑 `intel.py repair`。
- 情报库目录状态与文件内 `status` 不一致是设计如此（状态变化不移动文件），`check` 只给 info。
- `cdp.py` 报「今日已触发风控/已达上限」→ 当日不再访问该站点；状态在 `process/cdp/usage.json`。
- 同名误报（如「明德云学堂」）→ 补 `config/资讯监测.yaml` 的 `exclude`。

## 8. 交付约定

- 回复说清：做了什么、改了哪些文件、跑了哪些校验及结果；没做成的如实说。
- 生成物只通过脚本更新；不静默改；不跳校验。
- 用户要求提交时：提交信息一句话「改了什么 + 校验结果」，不夹带无关文件。
