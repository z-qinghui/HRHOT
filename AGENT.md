# AGENT.md — 竞对情报采集 Agent 执行手册

> 本文件是 Agent 在本仓库工作的**执行契约与索引**：做什么、按什么顺序、跑哪条命令、怎么算通过。
> 事实与规范（字段定义、信源结构、判定口径、总结提示词）以 `README.md` 为唯一真源；本文件只引用、不复制，冲突时以 README 为准。
> 人类读者从 `README.md` 开始；Agent 从本文件开始，再按 §2 的清单读 README 对应章节。

## 1. 角色与目标

- **角色**：竞对情报采集 Agent，在 `HRHOT/` 仓库内工作。
- **目标**：用可复现的配置与脚本维护「字段 / 信源 / 情报库 / 情报卡」四件套，为每家友商产出可复核的情报卡与情报库记录。
- **判定标准**：结果以落盘文件为准（`output/情报卡/`、`output/情报库/`、`process/`、`config/采集渠道信源.yaml`），不以聊天里的描述为准。
- **工作目录**：命令默认在仓库根 `HRHOT/` 执行；脚本按自身位置解析路径，在任意 cwd 也成立（cron 里写绝对路径即可）。

## 2. 必读清单（开工前，按顺序）

| # | 读什么 | 为什么 |
|---|---|---|
| 1 | `README.md` 的「目录结构」「快速开始」 | 仓库全景与最小可跑命令 |
| 2 | `config/采集渠道信源.yaml` | 信源真源：24 条、coverage、复核结论 |
| 3 | `config/竞对信息采集字段.yaml` | 字段真源（**生成物，禁手改**）：213 字段 |
| 4 | `template/友商情报卡模板.md`、`template/情报库模板.yaml` | 卡片/情报条目的字段与校验口径 |
| 5 | 任务相关：`config/友商清单.yaml`、`config/企查查工具映射.yaml` | 企业简称↔全称、企查查字段映射 |
| 6 | `config/采集节奏.yaml`（及本文 §5.0） | 字段分档、触发方式、哪些自动哪些手动 |

按任务再读 README 对应章节：信源维护 →「信源表结构」「增删改查」；可用性 →「可用性复核」；企查查 →「API 层」；情报库/卡 → 对应章节；排错 →「校验与报错」。

## 3. 命令速查（目的 → 命令 → 通过标准）

### 3.1 配置生成与校验

| 目的 | 命令 | 通过标准 |
|---|---|---|
| 生成字段文件（含 channels） | `python3 tools/csv_to_yaml.py` | 输出 5 类 / 20 组 / 213 字段 / 859 引用 |
| 校验信源表与字段文件 | `python3 tools/validate_sources.py --check` | `0 error / 0 warning` |
| 额外提示 CSV 差异（仅提示） | `python3 tools/validate_sources.py --check --csv` | 差异可解释（coverage 人工补源属预期） |
| 首次播种信源表（仅首次） | `python3 tools/seed_sources.py` | 24 条信源；已存在会被拒绝（`--force` 覆盖） |

### 3.2 信源可用性

| 目的 | 命令 | 通过标准 |
|---|---|---|
| HTTP 基线（不执行 JS） | `python3 tools/check_sources.py [--write] [--sample 商汤]` | 报告落 `process/信源可用性检查.md`；`--write` 回填 check_result |
| 浏览器复核（无人值守，默认 Playwright） | `./tools/run_browser_check.sh [--force] [--write] [--headed] [--ids id1,id2]` | 报告落 `process/浏览器复核记录.md`；回填 check_result / last_checked / check_method |
| 需登录态/强反爬（CDP） | `WA_ENGINE=cdp ./tools/run_browser_check.sh --force --write` | 同上；登录态存 `~/.cache/wa-profile` |

> 判定口径见 README「可用性复核」。HTTP 只能做基线；`需JS渲染 / 可达未确认` 必须浏览器复核。

### 3.3 企查查 API（采集主路径）

| 目的 | 命令 | 说明 |
|---|---|---|
| 校验凭证/CLI/连通 | `python3 tools/qcc.py check` | 实测 168 个工具 |
| 同步工具清单 | `python3 tools/qcc.py tools --refresh` | 落 `process/qcc/_tools/tools.json` |
| 探接口结构 | `python3 tools/qcc.py probe --company <全称> --server <服务> --tool <工具> [--param k=v]` | 打印 JSON 骨架，据此填 mapping 的 path |
| 采集并写卡 | `python3 tools/qcc.py collect --company <全称> --reuse --write-card output/情报卡/<简称>.md` | 原始 JSON 落 `process/qcc/<企业>/`；`--reuse` 复用已落盘 JSON，不重复计费；`--offline` 仅用缓存、缺工具跳过、绝不联网 |
| 批量（cron） | `./tools/run_qcc_collect.sh` | 日志 `process/qcc/_logs/` |
| MCP 配置（探索用，勿常驻） | `python3 tools/qcc.py mcp --format json`（或 `dsh`） | 按 `~/.dsh/patches/qcc-mcp.yml` 临时加载 |
| 离线自测 | `python3 tools/qcc.py selftest` | 不联网，验证解析逻辑 |

### 3.4 巨潮（深证信）API（双轨：上市 / 非上市）

友商清单是动态的，**先判上市再选轨**：`stock/p_stock2101`（无必填参数）一次拉全市场
「机构名称↔证券代码」，命中走 `scode` 轨，未命中走 BIGDATA 轨。两轨用统一社会信用代码对齐
（`p_stock2100.F050V` = `p_com_patent.CRECODE` = `p_gsinfo_batch.credit_code` = 企查查 credit_code）。

| 目的 | 命令 | 说明 |
|---|---|---|
| 校验凭证 + 拉接口树 | `python3 tools/cninfo.py check` | **用免费接口 `p_stock2100` 验 token，不计费**；树落 `process/cninfo/doc_tree.json`（唯一接口名 2081 个） |
| 查接口编码 | `python3 tools/cninfo.py apis --grep <词>` / `--like <正则>` | **只读文档站，不计费** |
| 看入参/真实输出字段 | `python3 tools/cninfo.py doc --name <接口>` | **只读文档站，不计费** |
| 探返回结构 | `python3 tools/cninfo.py probe --name <接口> --param k=v` | 真实调用；原始返回落 `process/cninfo/` |
| 抓字段中文名 | `python3 tools/cninfo.py dict [--all] [--force]` | **只读文档站，不计费**；落 `process/cninfo/字段字典.json` |
| 反查字段含义 | `python3 tools/cninfo.py dict --grep <中文词>` / `--api <接口>` | 例：`--grep 律师` → `p_stock2100.F040V` |
| 重渲染中文对照 | `python3 tools/cninfo.py zh [--company <简称>] [--md]` | **离线**，只读 `process/cninfo/` 缓存，不碰网络与 token |
| 由中文数据落卡 | `python3 tools/cninfo.py card [--company <简称>] [--dry-run]` | **离线、不计费**：读 `中文数据.json`，按**中文字段名**取数写入 `output/情报卡/`；值没变不重写，来源摘录列同步写成中文字段名 |
| 生成选列配置 | `python3 tools/cninfo.py columns --build` | 由映射表 `keys` ∪ 代码必需列生成 `config/巨潮采集列.yaml`，并用字段字典+缓存响应对账 |
| 查看选列效果 | `python3 tools/cninfo.py columns` | 每接口 选列/全列 与「是否支持 `@column`」；`collect` 默认带选列，`--full-columns` 关 |
| 选型与分工 | 读 `config/巨潮接口清单.md` + `config/巨潮接口映射.yaml` | **双轨**：上市走 scode 轨（年报级），未上市走 BIGDATA 轨 |
| 缺口规划 | 读 `config/字段缺口与获取方案.md` | 字段缺口按 5 桶（结构化直取/网页自动化/需人工/主观推断/结构不可得）+ 20 组方案 + 三阶段路线；**排期前先看它，不要重复试已判定不可得的字段** |

**字段只有英文键——文档有中文名，响应体没有**：`format=csv/xml/xlsx` 与 `@column` 选列拿到的仍是
`F040V` / `SECNAME`，`@column=中文名` 返回 200 但记录为空。中文名只存在于文档站元数据
（`outputParameter.fieldChineseName`），所以映射不可避免；做法是**自动抓取 + 嵌进输出**，读的人不必反查：

- `<组>__<接口>.json`：接口原样（英文键），用于取证核对、`--reuse` 离线重放、机器解析；
- `中文数据.json`：**一家企业一份**，全部接口合并，`记录` 以**中文字段名**为键，`字段` 段自带 `英文键→中文名` 与来源标记；
- `采集结果.md`：该企业的结论与关键表（汇总版）；`_调用参数.json`：每接口实际入参（已去 token）。

逐接口的 Markdown 表格（单条竖表、多条横表）改为**按需**：`cninfo.py zh --md`，看完即可删，不常驻。

**落卡也走中文名**：`cninfo.py card` 只读 `中文数据.json`，取值一律用中文字段名
（`员工总数`/`投资方`/`专利名称`…），不再硬编码 `STAFFNUM`/`F002V`；字段值、来源 URL、来源摘录三处同时受益。
`采集结果.md` 与卡片是同一套中文口径，改字段名只需重跑 `dict` + `zh` + `card`，脚本不用动键。
截断要说清楚：`总数 2097 / 本页 20` 的接口值统一带「（本页取前 N 条，总数 M）」，不当全量写。
`cid` 口径的 `p_branchs` 会把关联公司一并返回，真分支按「名称以本企业全称开头」过滤后计数。

**选列**：`@column=a,b,c` 实测只有 `stock/*`（以及 `sysapi/` `cninfo/` `info/` 组）认，`bigdata/*` 静默忽略返回全列。
`collect` 默认按 `config/巨潮采集列.yaml` 带选列（安硕实测 `p_stock2246` 76 KB → 13 KB），
**但省的是流量不是钱——一次请求仍算一次调用**。代码直接读取的列（`CODE_REQUIRED`）会被强制补齐，
所以 `--full-columns` 只在排查「字段莫名变空」时用；改选列后务必比对写卡字段数与报告正文。

中文名来源只有两处：文档站 `fieldChineseName`（`dict` 自动抓、缓存到 `字段字典.json`，478 字段），
代码里显式补标的 14 个漏标键（推断的标 `◇`，`来源` 字段写明）。**其余显示 `英文键（未标注）`，不得臆造。**

**能力范围（其他信源拿不到时才走巨潮）**

| 项目字段 | 其他信源 | 巨潮接口 | 门槛 |
|---|---|---|---|
| 员工总规模 / 学历 / 职能划分 | 企查查仅「人员规模」区间 | `p_stock2107` | 上市 |
| 各业务营收占比 / 分产品毛利 | 无 | `p_stock2352` | 上市 + **需包时长** |
| 大客户占比 / 核心供应商 | 无 | `p_stock2258`（`subid`=证券代码）、IPO 期 `p_cninfo5055` | 上市 |
| 诉讼 / 处罚（带金额、影响判断） | 企查查仅摘要 | `p_stock2246`、`p_stock2248` | 上市 |
| 招投标 / 政企合作 | 无 | `p_com_tendering` | 上市 |
| 专利 / 软著 / 商标明细 | 企查查仅数量 | `p_com_patent`、`p_regcyright`、`p_tm` | 两轨 |
| 招聘 / 独立 APP / 融资明细 | 无 | `p_job`、`p_APP`、`p_financinghistory` | 非上市，需 `cid`（受阻） |

**按需采集工作流（巨潮不接 cron，跑前必验 token）**

1. **判上市**：查 `process/cninfo/seccode_index.json`（7,406 条，全称→代码）；命中走 `scode` 轨，未命中走 BIGDATA 轨。
2. **验 token**：`python3 tools/cninfo.py check`（内部打免费接口 `p_stock2100`；**不要**拿需包时长的 `p_gsinfo_batch` 验，它只会回 415）。
3. **见 `405 token过期` 立即停手**：不重试、不换接口凑数、不用旧数据或推测值填卡。
4. **引导人工更新 token**——把这句原样发给用户：

   > 巨潮 API 的访问令牌已过期（有效期 2 小时，无法程序化续期）。
   > 请登录 <https://webapi.cninfo.com.cn/>，进入「个人中心 → 我的凭证」，点「重新获取 Token」，
   > 把新 Token 覆盖到 `config/.env` 的 `CNINFO_ACCESS_TOKEN=`，完成后回我一句，我继续采集。

5. **重跑 check**：`200` 才继续；若是 `415`，说明该接口需购买包时长——**不要再去折腾 token**，如实告知该字段暂不可得。
6. **2 小时内取证落卡**：批量落卡用 `python3 tools/cninfo.py collect --company <简称> --reuse --write-card output/情报卡/<简称>.md`（复用 `process/cninfo/` 缓存 JSON，离线跑不重复计费，上市轨年报级字段自动写卡并逐字段登记接口 URL）；单条用 `python3 tools/cninfo.py src --api <接口> --param <键=值> --card <卡> --label <用途>`。置信度按数据性质记：接口抽取 4，能锚定公告/年报原文的 5 并登公告 URL。原始返回留 `process/cninfo/`。

> 三种失败码别混：`402` = 参数没传全（补 `page` / `subid`）、`405` = token 过期（走第 3–5 步）、`415` = 没买包时长（找用户决策，别动凭证）。

### 3.5 情报库与情报卡

| 目的 | 命令 | 说明 |
|---|---|---|
| 写一条情报 | `python3 tools/intel.py add --title … --summary … --url … --published … --source … --company … --field …` | 自动编号、URL 去重；**落成 `output/情报库/<title>.yaml`**（一条一个文件，平铺不建子目录）；可选 `--collected --topics --tags` |
| 复核情报 | `python3 tools/intel.py review <id> --status 已入库 --note … --reviewer …` | 非「待复核」必须填 reviewer |
| 查候选情报 | `python3 tools/intel.py list --field <字段名> [--company <简称>] [--status 已入库,已引用]` | `--field` 用卡片字段中文名；`--json` 供脚本消费 |
| 看一条情报 | `python3 tools/intel.py show <id> [--json]` | `--json` 供 `card.py src --intel` 读取 |
| 增量水位线 | `python3 tools/intel.py latest --source <信源> [--company <简称>]` | 返回已入库最新发布日期 |
| 全库校验 | `python3 tools/intel.py check` | 扫目录（含日期子目录）并按 `collected` 统计每天条数；0 error；exit 1 = 有错；未按日期归档 / 文件名与 title 不一致给 warn |
| 重命名/归位 | `python3 tools/intel.py repair` | 按 `collected` 把条目移进对应日期目录、按 title 重排文件名（含非法字符替换），幂等；旧版平铺文件也靠它归位 |
| 迁移旧库 | `python3 tools/intel.py migrate --from <旧单文件>` | 把 `entries:` 列表拆成一条一个文件 |
| 建卡 | `python3 tools/card.py init <简称>` | 写 created / created_seal |
| 登记 API 来源 | `python3 tools/card.py src <卡> --id qcc|cninfo-api --url <接口URL含查询词> [--excerpt <接口名>]` | 返回 `[S#]`；情报ID 记 `—`；**不登记平台首页** |
| 引用已审核情报 | `python3 tools/card.py src <卡> --intel <情报id>` | 自动填情报ID/标题/原文URL，并把该情报置「已引用」；只接受 `已入库/已引用`；重复引用复用同一 `[S#]` |
| 列字段候选情报 | `python3 tools/card.py candidates <卡> <字段ID>` | 按发布日倒序列出该字段的已审核情报，标出已引用编号 |
| 原子更新字段 | `python3 tools/card.py set <卡> <字段ID> --value … --src S1 --conf 4 --status 已验证` | 旧值进历史，输出待刷新清单 |
| 列待刷新总结 | `python3 tools/card.py stale <卡>` | 连同依据材料与 prompt 输出 |
| 封印总结 | `python3 tools/card.py seal <卡> G:C1-G1 [--text …]` | 键：`G:分组` / `C:维度` / `T:TOP` / `K:TOP` |
| 重算 / 校验 | `python3 tools/card.py sync <卡>` / `check <卡>` | check 校验来源引用指向存在且已审核的情报；有 error 退出码 1 |
| 升级卡 | `python3 tools/card.py upgrade <卡>` | 字段增删后补齐缺失字段块；旧 5 列来源表迁到 6 列（补「情报ID」） |
| 生成模板 | `python3 tools/gen_intel_card.py` | 字段 YAML 变更后重生成模板 |

**来源引用两轨**（决定一个字段的依据怎么写）：

| 数据类型 | 是否进情报库 | 来源引用写法 | 置信度 |
|---|---|---|---|
| 媒体资讯 / 官网变化 / 巨潮公告类（有标题+URL+日期的事件） | **进**：`intel.py add` → 复核 `已入库` | `card.py src --intel <id>`，登记表带情报ID+标题+原文URL | 法定披露 5；媒体 3；官方一手 4 |
| 企查查 / 巨潮接口回的结构化快照（工商、股东、资质、专利数、营收占比） | **不进**（没有独立原文标题/发布日期，且属稳定属性而非事件） | `card.py src --id qcc|cninfo-api --url <接口URL含查询词>`，情报ID 记 `—` | 4；能定位到公告原文的改登公告 URL 并记 5 |

## 4. 硬约束（违反即返工）

1. **单一真源**：字段↔信源的对应关系只写在信源表 `coverage`；字段文件的 `channels` 由 `csv_to_yaml.py` 反查生成。
2. **生成物禁手改**：`config/竞对信息采集字段.yaml`、`template/友商情报卡模板.md` 是生成物；改字段走 CSV + 脚本。
3. **卡片只走 card.py**：不手改卡片字段区块与 `<!-- summary -->` 注释；总结重写后必须 `seal`。
4. **提示词只在 README**：「总结生成规则与提示词」章是唯一真源，`card.py` 直接读取；不要改 `#### prompt:<键>` 标题格式。
5. **密钥**：只放 `config/.env`（600、已 gitignore）；不打印、不进命令行参数、不提交。
6. **计费**：企查查与巨潮均按调用计费（巨潮还需先在控制台订购对应接口）；巨潮的 `doc`/`apis` 只读文档站不消耗额度，调字段前先用它们把参数摸清；只采映射表内的结构化字段，主观判断类（技术路线、组织层级、技术壁垒等）走网页/访谈/年报；探索用 `probe` / `raw`，采集用 `collect --reuse`。
7. **信源准入**：只收 Agent 可执行（网页/登录可完成）的信源；线下访谈、人工试用不加；移除标签记入 `excluded_legacy_labels`。
8. **情报库写入**：只经 `intel.py add`；来源/企业/字段必须在册；状态流转用 `review`；**一条情报一个文件，落 `output/情报库/<标题>.yaml` 平铺、不建子目录**（标题里的文件名非法字符由 `sanitize()` 转全角，要归位跑 `repair`）。
9. **路径**：不写死本机绝对路径（cron 除外）；脚本已按自身位置解析。
10. **不许跳校验**：交付前必须过 §6 的校验关。
11. **巨潮按需、不接 cron**：其他信源拿不到而巨潮能力范围内时临时取用；token 过期一律按 §3.4 第 3–5 步引导人工更新，不得以旧数据、推测值或跳过字段静默降级。
12. **输出分区**：`output/` 只放最终产出（`情报卡/`、`情报库/`）；原始响应、运行态、复核报告等过程数据一律落 `process/`（脚本内为 `PROCESS` 常量）。**不新建「往 output/ 塞中间文件」的路径**，也不手工在两者间搬文件。
13. **情报引用**：卡片字段以情报为依据时，只能用 `card.py src --intel <id>`（引用后情报自动置「已引用」），**不得手抄 title/URL**，也不得引用 `待复核/已驳回` 的情报；API 结构化快照（企查查/巨潮接口）**不建情报**，直接 `card.py src --id qcc|cninfo-api --url <接口URL含查询词>` 登记，情报ID 记 `—`。来源登记表用 6 列（旧 5 列卡片跑 `card.py upgrade` 迁移）。
14. **巨潮字段中文名**：原始 JSON 保留英文键，不得为「好看」改写成中文键（会破坏 `--reuse` 与取证）；中文名只写进 `中文数据.json`（一企业一份，`记录` 用中文键），逐接口 `.zh.md` 按需渲染、不常驻。落卡用 `cninfo.py card`，取值走中文字段名。中文名来源只认 `字段字典.json`（文档站抓取）+ 代码里显式补标的漏标键，**不得臆造**；查不到就显示 `英文键（未标注）`。计数一律取接口的 `总数`，本页条数另写「（本页取前 N 条，总数 M）」，不得把截断当全量。

## 5. 标准工作流

### 5.0 友商调研总流程（从最终产出倒推）

**最终产出**：每家友商一张情报卡（`output/情报卡/<简称>.md`，5 维度 20 分组 213 字段 + 顶层结论）＋ 情报库条目（`output/情报库/<标题>.yaml`，**一条情报一个文件、平铺**，带来源/企业/字段归属）。
两者的关系：**情报卡 = 稳定属性（回答「它是什么样」）；情报库 = 动态事件（回答「它最近做了什么」）**。情报库条目的 `fields` 就是卡片字段名，因此可按 `(企业, 字段)` 反查已审核情报；落卡时用 `card.py candidates <卡> <字段ID>` 取候选、`card.py src --intel <id>` 引用——登记表里的「情报ID」列负责回链，`check` 校验引用有效。企查查/巨潮接口回的结构化快照不进库，直接登记接口 URL（判据见 §3.5 两轨表）。

#### A. 先判这家友商走哪条链路（每家友商开工前做一次）

| 判断 | 方法 | 结果 |
|---|---|---|
| 是否上市/挂牌 | 查 `process/cninfo/seccode_index.json`（7,406 条，按全称匹配） | 是 → **上市轨**（`scode`）；否 → **非上市轨**（公司名 / `cid`） |
| 工商全称是否有效 | 企查查 `get_company_registration_info` 返回 `企业名称` 与清单一致 | 不一致 → 在 `友商清单.yaml` 用 `aliases` 登记曾用名，**不擅自改 `full`**，报告用户确认 |
| 是否有独立融资主体 | `cninfo.py collect` 日志「融资库反查到 cid」 | 无 → 只能拿名称类接口，`cid` 类字段如实标「未取得」 |

#### B. 字段分四档（按「变化快慢 × 信源能否无人值守」划）

分档以**分组**为单位（`C维度-G分组`），同一分组的字段取数口径一致。

| 档 | 节奏 | 触发方式 | 覆盖分组（字段数 / 高优先） | 信源（均可无人值守） |
|---|---|---|---|---|
| **T1 周更** | 每周一 | **自动**（cron，仅无登录态来源） | C1-G1 企业主体 + C1-G4 经营与资本（**30 / 20**） | 企查查 API（工商/融资/风险）、财经媒体（融资动态）、官方披露（公告） |
| **T2 月更** | 每月 1 日 | **半自动**（cron 采集 + 人工复核后落卡） | C1-G2 业务产品、C1-G3 市场定位、C3 商业模式与核心竞争力全 4 组（**58 / 19**） | 企业官网/校招站（页面指纹变化才入库）、研究机构、券商研报、财经媒体 |
| **T3 季更/事件** | 每季度或有信号时 | **手动触发**（人工发起，Agent 执行） | C2 组织与人才全 4 组（**29 / 15**） | 招聘平台（岗位快照差分）、职场社区 —— **多为登录态**，需人工续登录 |
| **T4 年更/一次性** | 建卡时一次 + 每年或友商换薪酬体系时 | **手动触发** | C4 薪酬激励全 4 组、C5 综合福利全 4 组（**96 / 56**） | 招聘平台 JD、职场社区点评、官方披露（股权激励公告）—— 变化极慢，噪声大 |

> 合计 213 字段 = 30 + 58 + 29 + 96。**T4 虽然字段最多（占 45%），却是变化最慢、最不需要自动化的一档**——别把它塞进周更。

#### C. 两类触发的执行规则

**自动（cron）只放「脚本类、无登录态、凭证长期有效」的任务**，统一入口 `tools/run_weekly.sh`：

```bash
# 已写入当前用户 crontab（2026-12-01）：每周一 09:10
10 9 * * 1 /home/xiaoming.zhou/myproject/HRHOT/tools/run_weekly.sh >> /home/xiaoming.zhou/myproject/HRHOT/process/weekly/cron.log 2>&1
```

| 步骤 | 做什么 | 备注 |
|---|---|---|
| 企查查 T1 周更 | `run_qcc_collect.sh`，友商清单全部企业 | 按调用计费；预检 `QCC_API_KEY` |
| 官网页面指纹 | `site_watch.py`，变了就作为「待复核」情报写入情报库 | 对应 T2 的「官网变了才入库」 |
| 资讯采集 | `news_watch.py`（Playwright 渲染媒体搜索页）→ 过滤 → 情报库待复核 | 事件流；配置 `config/资讯监测.yaml` |

- **防重入**（`process/weekly/.lock`）：上一次未跑完则本次跳过，避免企查查重复扣费。
- **失败标记**：任一步失败写 `process/weekly/LAST_FAILED`（含失败步骤与日志路径），全部成功则删除——**人只需看这个文件是否存在**。
- 有官网页面变化时，日志末尾提示 `process/site_watch/pending.md` 待复核。
- **巨潮不进 cron**：令牌 2 小时过期且无法程序化续期（见 §3.4）。
- 登录态信源（天眼查、BOSS、脉脉）**不进 cron**：登录过期会静默产出空结果，不得当作「本周无新增」。
- 采集与总结**解耦**：cron 只负责采集/入库；卡片总结刷新（`stale` → 重写 → `seal`）在人工复核后触发。

**所有自动发现的内容统一进情报库「待复核」**（官网变化、资讯都经 `tools/intel_sink.py` 调 `intel.py add`，不留在临时文件里）。
人只看一个入口：`python3 tools/intel.py list --status 待复核`。复核用 `intel.py review <id> --status 已入库|已驳回 --reviewer <人>`。

资讯采集的质量关（宁漏勿错）：标题必须含企业词；**必须有可信发布日期**（列表上抽不到再看链接日期，再对已验证带标准元数据的信源进文章页取，仍无则丢弃）；
命中排除规则（`config/资讯监测.yaml` 的 `exclude`，新误报先补这里）丢弃；同 URL 去重；每家每次最多 12 条。
**页面渲染失败会单独列出，不当作「没新增」**；36氪当前对本机返回验证页，已暂停启用，不绕过。

**手动触发的三种场景**：

| 场景 | 谁发起 | 做什么 |
|---|---|---|
| **新友商入库**（一次性） | 人工往 `友商清单.yaml` 追加一条 | 跑全部四档（T1→T4）建卡，见 §5.0-D |
| **巨潮按需取证**（友商上市/需要营收占比等） | 人工或 Agent 发现其他信源缺口 | 先 `cninfo.py check`；`405` 立即停手，**引导人工更新 token**（话术见 README §4），更新后 2 小时内完成取证 |
| **T3/T4 定期复核**（季度/年度） | 人工 | 招聘快照差分 + 点评抽样；登录态过期时先引导人工续登录 |

#### D. 单家友商的标准执行顺序（新建卡 / 全量更新）

```
 0. 准备    友商清单登记 → card.py init <简称> → 判上市轨/非上市轨（§5.0-A）
 1. T1 事实  qcc.py collect --write-card（工商/融资/风险，22 个字段）
             └ 已上市：cninfo.py collect 补员工结构/营收/诉讼处罚/招投标（走上市轨）
 2. T2 画像  官网 + 研究机构 + 券商研报 + 财经媒体 → card.py set（业务/市场/商业模式）
             └ 上市：公告原文取营收结构、研发投入、股权激励
 3. T3 组织  招聘平台岗位聚合 + 点评 → 推断组织/团队/人才配比（须标置信度 2~3，不写成事实）
 4. T4 福利  JD 与点评抽样 → 薪酬/社保/福利
             └ 上市：股权激励公告（置信 5）
 5. 事件流   资讯类信源增量 → intel.py add（动态事件，带 fields 归属）→ 复核 已入库
             └ 事件类字段落卡：card.py candidates → src --intel → set --src S#（§5.5）
 6. 收口     card.py sync → check → stale → 重写总结 → seal → check（§5.4）
```

**每个字段写入必须带**：来源登记（`card.py src`）、置信度（按信源类型：法定披露 5 / 权威库 4 / 行业媒体与招聘 3 / 二手 2 / 传闻 1）、状态（已验证须有来源）、核验日期。取不到的字段**如实留「待采」或标「不适用」**，不得用推测值填充。

#### E. 信源类型 → 字段口径 → 失败处置

| 信源类型 | 代表信源 | 擅长字段 | 登录态 | 失败/缺口的处置 |
|---|---|---|---|---|
| 工商与企业数据库（API） | 企查查 | C1 企业主体、经营与资本 | 否（凭证长期） | 失败退出码 1 → 修凭证，**不降级到网页** |
| 工商与企业数据库（API） | 巨潮 | 上市友商年报级字段；非上市的知产/开庭/股东/高管 | 否，但 **token 2 小时** | `405` 停手→引导人工更新 token；`415` 说明需购包时长，**如实报缺** |
| 官方披露 | 巨潮网、上交所、深交所 | 营收结构、股权激励、重大合作 | 否 | 页面渲染失败走浏览器复核 |
| 财经与行业媒体 | 36氪、钛媒体、界面等 | 融资动态、战略、行业奖项、重大合作 | 否（财新需登录） | 无新增即无新增，**以 `latest` 水位线判断**，不当失败 |
| 研究机构 / 券商研报 | 艾瑞、易观、东方财富研报 | 市场占有率、行业排名、盈利模式 | 易观需登录 | 取不到不硬凑，标「待采」 |
| 企业自有站点 | 官网、校招站 | 产品清单、客群、文化、培训、福利口径 | 否 | **页面指纹变了才入库**，没变不入库 |
| 招聘平台 | BOSS、猎聘 | 岗位结构、团队设置、薪酬区间、福利 | BOSS 需登录 | 自存每周快照做**岗位差分**；登录过期**引导人工续登录** |
| 职场社区与点评 | 脉脉、职友集、牛客等 | 加班文化、福利落地、组织氛围 | 脉脉需登录 | 主观内容**置信度上限 2**，且需多源交叉 |

#### F. 总流程的硬性约束（不得违反）

1. **登录态/过期类失败不得静默降级**：空结果要和「真无数据」区分——输出必须标注「重试 N 次仍为 0」，连续两周空结果视为信源失效，告警人工。
2. **失败响应不覆盖成功数据**（巨潮 `*.failed.json` 规则）。
3. **主观判断类字段**（技术路线、组织层级、技术壁垒、企业文化）只能由多源**推断**，置信度 ≤ 3，且卡片中写明「推断」。
4. **成本控制**：企查查/巨潮按调用计费；周更只跑 T1 的映射字段，不全量刷 213 字段。
5. **采集与总结解耦**：采集入库后人工复核，才触发总结刷新与 `seal`。


### 5.1 新增 / 修改信源

1. 判断 Agent 可执行（不能 → 不加，写 `excluded_legacy_labels`）。
2. 在 `config/采集渠道信源.yaml` 复制记录，改 `id/name/url/search_url/reason`，填 `coverage`（`category/group/fields` 必须与字段文件一致）。
3. `created_at` / `updated_at` 写当天。
4. `python3 tools/csv_to_yaml.py && python3 tools/validate_sources.py --check`。
5. 有 `search_url` 的跑一次 `check_sources.py` 或 `run_browser_check.sh` 并回填。
6. **通过**：校验 0 error；复核结论已回填。

### 5.2 新增字段

1. 改 `input/竞对信息采集规整表 - Sheet4.csv`。
2. `python3 tools/csv_to_yaml.py`（新字段以 `channels: []` 出现）。
3. 到信源表补 `coverage`。
4. `python3 tools/validate_sources.py --check`。
5. `python3 tools/gen_intel_card.py` → 已有卡 `python3 tools/card.py upgrade <卡>`。
6. **通过**：字段数/引用数更新；校验 0 error；模板与卡片同步。

### 5.3 采集一家友商（企查查）

1. `python3 tools/qcc.py check`（失效先修凭证，见 README「API 层」）。
2. 需要时 `probe` 确认结构（接口返回扁平中文键、无 data 包裹）。
3. `python3 tools/qcc.py collect --company <工商全称> --reuse --write-card output/情报卡/<简称>.md`。
4. `python3 tools/card.py check output/情报卡/<简称>.md`。
5. **通过**：`process/qcc/<企业>/采集结果.md` 有结果；卡片字段已写；check 无新增 error。

### 5.4 更新情报卡总结（固定链路）

1. `set` 更新字段 → 记下输出的待刷新清单。
2. `stale` 取依据材料 + prompt。
3. 按 prompt 规则重写总结块（只改正文，不改注释标记）。
4. `seal` 封印（分组 → 维度 → 顶层逐层）。
5. `sync` + `check`。
6. **通过**：相关项已从 `stale` 清单消失；`check` 0 error。

### 5.5 写入 / 复核情报 / 由情报落卡

1. `intel.py add …`（摘要 ≤150 字；发布日期 `YYYY-MM-DD` 或带时分秒）→ 自动落成 `output/情报库/<标题>.yaml` 一个文件（平铺、不建日期子目录；采集日期记在条目 `collected` 字段里）。
2. `intel.py check`。
3. `intel.py review <id> --status 已入库 --reviewer …`（需要时）。
4. **由情报落卡**（事件类字段）：
   - `card.py candidates <卡> <字段ID>` 看该字段的已审核候选（按发布日倒序，标出已引用编号）；
   - `card.py src <卡> --intel <情报id>` → 返回 `[S#]`，情报自动变「已引用」；
   - `card.py set <卡> <字段ID> --value … --src S# --conf … --status 已验证`。
   - **只接受 `已入库/已引用`**；`待复核/已驳回` 会被拒绝。API 快照（企查查/巨潮接口）不走此流程，直接 `src --id … --url <接口URL>` 登记。
5. `card.py check <卡>` → 引用有效、状态合规、0 error。
6. **通过**：add 成功且未触发 URL 重复；`intel.py check` 0 error；卡片 `check` 0 error。

### 5.6 信源可用性复核

- 日常：`./tools/run_browser_check.sh`（只跑未复核条目）。
- 全量：`--force --write`。
- 指定：`--ids boss-zhipin,tianyancha,maimai`。
- 登录墙条目登录后复测；BOSS直聘/天眼查/脉脉无账号时保持「需登录」。
- **通过**：报告落盘；`check_result/last_checked/check_method` 已回填。

## 6. 交付前校验关

| 改动类型 | 必跑命令 | 通过标准 |
|---|---|---|
| 信源表 / 字段文件 / CSV | `python3 tools/csv_to_yaml.py` + `python3 tools/validate_sources.py --check` | 0 error / 0 warning |
| 采集节奏 / 分档调整 | `python3 tools/validate_cadence.py` | 0 error；4 档完整覆盖 20 分组 / 213 字段；auto 档不含登录态信源与 cninfo-api |
| 情报卡 | `python3 tools/card.py check <卡>` | 0 error；warning 仅为「待刷新」并说明是否已处理 |
| 情报库 | `python3 tools/intel.py check` | 0 error；无「未按采集日期归档」warn |
| 浏览器复核结果 | 报告已落盘 + 信源表回填 | check_result / last_checked 已更新 |
| 工具脚本变更 | 受影响命令 `--help` + 相关校验（必要时 `qcc.py selftest`） | 命令可跑，无回归 |
| 提交前 | `git status` / `git diff` | 无密钥、无大文件、无生成物误改 |

## 7. 排错索引

- 报错表 → README「校验与报错」。
- HTTP/浏览器判定口径 → README「可用性复核」。
- 企查查映射与整形（rewrite / format）→ README「API 层」+ `config/企查查工具映射.yaml`。
- 卡片指纹 / 级联过期 / 封印 → README「友商情报卡」。
- 已踩过的坑：
  - 系统 `python3`(3.7.3) 与 conda base(3.13) 是两套解释器；PyYAML 装在哪个解释器，就用哪个跑脚本。
  - `qcc` 不在 PATH（`~/.npm-global/bin`）；`qcc.py` 与 cron 脚本会自行补 PATH。
  - 企查查网页 405 / 登录墙 → 走 API，不抓网页。
  - Playwright 容易被识别 → BOSS直聘等用 CDP；企查查已改 API，不参与浏览器复核。
  - 卡片来源每跑一次会新增 `[S#]` → 复用已有 qcc 行。

## 8. 交付约定

- 回复说清：做了什么、改了哪些文件、跑了哪些命令、校验结果。
- 生成物只通过脚本更新；不静默改；不跳校验。
- 文件落点：**最终产出**——卡片 `output/情报卡/<简称>.md`、情报库 `output/情报库/`（一条一个 yaml，文件名 = title，平铺不建子目录）；**过程数据**——`process/信源可用性检查.md`、`process/浏览器复核记录.md`、企查查原始 `process/qcc/`（gitignore）、巨潮原始 `process/cninfo/`、运行态 `process/weekly/`、`process/site_watch/`、`process/news_watch/`、主体解析 `process/entities.yaml`。
- 若用户要求提交：提交信息为一句话「改了什么 + 校验结果」，不夹带无关文件。

## 9. 与 README 的分工（内容规划）

| 内容 | `README.md`（人读 / 真源） | `AGENT.md`（Agent 执行） |
|---|---|---|
| 项目定位与目录结构 | 详细说明、维护 | 只给必读清单，不重复 |
| 信源表结构 / 字段口径 | 完整定义与示例 | 只写「以 README 为准」+ 关键约束 |
| 可用性复核判定 | 判定表、脚本行为 | 命令 + 通过标准 |
| 增删改查 | 完整步骤 | 工作流编排（顺序、通过条件） |
| 校验与报错 | 完整报错表 | 交付前校验关 + 排错索引 |
| 情报库 / 情报卡 | 命令参考与规则 | 固定工作流 + 硬约束 |
| 总结提示词 / 我方定位 | **唯一真源**（脚本读取） | 不复制，指向 README |
| Agent 角色、约束、交付 | 不含 | 全部 |

> 新增内容按此表归位：**规范与知识进 README，执行协议进 AGENT.md**；两边不重复对方的内容。
