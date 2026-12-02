# 竞对信息采集字段与信源维护手册

把「科技类友商调研」的采集字段、采集信源、友商情报卡与情报库拆成可机读配置与脚本，并附可重复执行的信源复核流程。目录按「谁写、谁读」分成七类：文档、配置与数据、原始输入、模板、脚本、最终产出（`output/`）、过程数据（`process/`）。本 README 面向人读，是规范与参考手册；Agent 的执行契约、命令索引与工作流见根目录 `AGENT.md`。

## 友商调研任务总览（先看这里）

**一句话**：对每家友商产出两样东西——一张**情报卡**（它是什么样）和一批**情报条目**（它最近做了什么），
由 Agent 按固定节奏去各个信源取数，人只在「几个关键节点」介入。

### 最终交付什么

| 交付物 | 回答的问题 | 内容 | 位置 |
|---|---|---|---|
| **友商情报卡** | 这家友商是什么样？ | 5 个维度 · 20 个分组 · 213 个字段，顶部有一页结论 | `output/情报卡/<简称>.md` |
| **情报库** | 这家友商最近做了什么？ | 一条新闻/公告一条记录，标明涉及哪家、哪个字段；**一条一个文件、平铺** | `output/情报库/<标题>.yaml` |

五个维度：企业基础信息 · 组织与人才 · 商业模式与竞争力 · 薪酬激励 · 综合福利。

### 数据从哪来

| 信源类型 | 例子 | 给我们什么 | 是否要人介入 |
|---|---|---|---|
| 工商数据库（API） | 企查查 | 工商、股东、融资、风险 | 否，凭证长期有效 |
| 官方披露 / 巨潮 | 巨潮、交易所 | 上市公司的营收结构、员工结构、诉讼处罚 | **是：巨潮令牌 2 小时过期，需人工更新** |
| 财经媒体、研究机构 | 36氪、艾瑞、研报 | 融资动态、行业地位、盈利模式 | 否 |
| 企业官网 | 官网、校招站 | 产品、客群、文化、福利口径 | 否 |
| 招聘平台、职场社区 | BOSS、猎聘、脉脉 | 组织与团队、薪酬福利 | **是：部分需登录，登录过期要人工续** |

### 什么时候采、谁来触发

按「字段变化的快慢」分成四档，**只有第一档是全自动的**：

| 档 | 内容 | 多久一次 | 怎么触发 |
|---|---|---|---|
| **周更** | 企业基本信息、融资与经营（30 个字段） | 每周一 | 🤖 自动 |
| **月更** | 业务产品、市场定位、商业模式、核心壁垒（58 个字段） | 每月 1 日 | 🤖 自动采集 + 👤 人工复核后落卡 |
| **季更 / 有事再做** | 组织架构、团队设置、人才配比（29 个字段） | 每季度，或友商有大动作时 | 👤 手动发起 |
| **年更 / 一次性** | 薪酬激励、综合福利（96 个字段） | 建卡时做一次，之后每年或友商调整时 | 👤 手动发起 |

另有一条**事件流**（媒体资讯、官网变化）：每周自动增量采集，**统一进情报库的「待复核」队列**——你只需要看这一处：`python3 tools/intel.py list --status 待复核`。没有新内容就是没有新内容，不算失败；某个媒体打不开会单独提示。

> 薪酬福利虽然占 45% 的字段，但变化最慢、来源最嘈杂，所以不进周更。

### 还有三类「需要时手动触发」

1. **新增一家友商**：往友商清单加一行，Agent 依次跑完四档建出整张卡。
2. **临时取证（巨潮）**：其他信源拿不到、而巨潮有的内容（如营收分产品、员工职能结构），需要时临时发起。
3. **友商上市或更名**：重新判定走上市口径还是非上市口径，补年报级字段。

### 人需要在哪里出手

| 什么时候 | 要做什么 |
|---|---|
| 巨潮提示「令牌过期」 | 登录巨潮 →「个人中心 → 我的凭证」→「重新获取 Token」→ 贴进 `config/.env` |
| BOSS、脉脉等提示「登录失效」 | 人工重新登录一次，再让 Agent 继续 |
| 每月落卡前 | 复核 Agent 采集的结果，再触发总结刷新 |
| 友商清单变更 | 新增友商、确认更名后的工商全称 |

### 三条底线（Agent 必须遵守）

1. **取不到就如实说取不到**，不拿旧数据或推测值凑数；空结果要和「确实没有」区分开。
2. **主观类字段**（企业文化、组织层级、技术壁垒等）只能多源推断，且在卡片里注明「推断」。
3. **采集与总结分开**：自动采集只入库，卡片总结由人复核后再刷新。

> Agent 的完整执行流程见 `AGENT.md` §5.0；各档字段与信源的机读配置见 `config/采集节奏.yaml`（`python3 tools/validate_cadence.py` 可校验）。

## 目录结构

```text
HRHOT/
├── README.md   人类入口：项目说明与参考手册（规范与提示词真源）
├── AGENT.md    Agent 入口：执行契约、命令索引、工作流与校验关
├── config/     配置与数据：字段、信源、友商清单、情报库数据
├── input/      原始输入：用户提供的表，脚本只读
├── template/   模板：情报卡模板（生成物）、情报库字段定义
├── tools/      可执行脚本：Python / Node / Shell
├── process/    过程数据：原始响应、运行态、复核报告（可随时重算或清理）
└── output/     最终产出：各友商情报卡与情报库
```

| 目录 | 文件 | 角色 | 是否手改 |
|---|---|---|---|
| `input/` | `竞对信息采集规整表 - Sheet4.csv` | 字段结构与采集优先级的原始表 | 手改 |
| `input/` | `专题调研.xlsx` | 竞对专题调研原始表 | 手改 |
| `config/` | `竞对信息采集字段.yaml` | 字段主数据：5 类 / 20 组 / 213 字段 + `channels` 信源引用 | **生成物，勿手改** |
| `config/` | `采集渠道信源.yaml` | 信源主数据：24 条，含 URL、检索入口、可信度、门槛、适用性、理由、采集定位、复核结论；`stats` 块（字段/信源数 + check_method + access_login）由 `csv_to_yaml.py` 生成 | **手改**（stats 除外） |
| `config/` | `友商清单.yaml` | 友商简称 ↔ 工商全称 | 手改 |
| `output/情报库/` | 情报条目数据：**一条情报一个 yaml，平铺在 `output/情报库/` 下（不建子目录，采集日期记在条目 `collected`）**；文件名 = 该条情报的 title（跨平台非法字符如 `/` `\` `:` `*` `?` `"` `<` `>` `|` 替换为全角等价字符、超 200 字节截断；重名追加 `[id前6位]`） | 走 `intel.py` |
| `template/` | `友商情报卡模板.md` | 卡片模板，由 `gen_intel_card.py` 生成 | 生成物 |
| `template/` | `情报库模板.yaml` | 情报条目的字段定义、必填与校验口径 | 手改 |
| `tools/` | `seed_sources.py` | 首次播种信源表（44 个原渠道标签 → 24 条信源，10 个标签类已排除） | 开发用 |
| `tools/` | `csv_to_yaml.py` | CSV → 字段文件，并从信源表反查注入 `channels` | 脚本 |
| `tools/` | `validate_sources.py` | 结构校验 + 双向一致性 + 同步漂移检测 | 脚本 |
| `tools/` | `check_sources.py` | HTTP 层可用性实测（不做 JS 渲染） | 脚本 |
| `tools/` | `browser_check.py` | 浏览器复核主程序（Playwright / CDP 双引擎） | 脚本 |
| `tools/` | `browser_check_pw.mjs` | Playwright 侧车：批量打开页面并取正文 | 脚本 |
| `tools/` | `run_browser_check.sh` | 无人值守入口：自动选引擎、跑复核、回填 | 脚本 |
| `tools/` | `login_helper.mjs` | 打开登录窗口，供人工登录登录墙信源 | 脚本 |
| `tools/` | `gen_intel_card.py` | 由字段 YAML 生成情报卡模板 | 脚本 |
| `tools/` | `card.py` | 友商情报卡维护（init/src/candidates/set/sync/stale/seal/check/upgrade）；`src --intel` 引用已审核情报 | 脚本 |
| `tools/` | `intel.py` | 情报库维护（add/review/latest/list/show/check/repair；一条一文件、文件名随 title 自动净化） | 脚本 |
| `process/` | `信源可用性检查.md` | HTTP 实测报告 | 生成物 |
| `process/` | `浏览器复核记录.md` | 浏览器复核报告 | 生成物 |
| `output/` | `情报卡/<企业>.md` | 各友商情报卡，由 `card.py init` 生成 | 走 `card.py` |
| `config/` | `.env` | API 凭证：企查查 `QCC_API_KEY` + 巨潮 `CNINFO_ACCESS_KEY/SECRET/TOKEN`，权限 600，已被 `.gitignore` 排除 | 手改，勿提交 |
| `config/` | `.env.example` | 上者模板 | 手改 |
| `config/` | `企查查工具映射.yaml` | 字段 → 企查查服务/工具/参数/取值路径；`tool` 由 `qcc.py map` 自动补全 | 半自动 |
| `config/` | `巨潮接口清单.md` | 巨潮（深证信）2081 个接口里挑出的可用子集，含入参、输出键名、与企查查分工 | 手改 |
| `config/` | `字段缺口与获取方案.md` | 情报卡字段缺口复盘（20 组完成度）、缺口分桶、逐组获取方案、三阶段路线图与待决策项 | 手改（方案，不含执行） |
| `config/` | `巨潮接口映射.yaml` | 字段 → 巨潮接口/参数/取值路径（草案，`path` 待 token 校准） | 半自动 |
| `config/` | `巨潮采集列.yaml` | 每接口的 `@column` 选列清单（映射表 `keys` ∪ 代码必需列，`columns --build` 生成）；只对 `stock/*` 生效 | **生成物，勿手改** |
| `config/` | `采集节奏.yaml` | 字段分档（周更/月更/季更/年更）× 触发方式（自动/半自动/手动）× 信源，另含按需任务与事件流；`validate_cadence.py` 校验与字段表一致 | 手改 |
| `tools/` | `qcc.py` | 企查查 CLI 封装（check/sync/tools/map/probe/raw/collect/mcp/selftest）；`collect --reuse/--offline/--write-card` | 脚本 |
| `tools/` | `run_qcc_collect.sh` | 企查查批量采集入口，可直接接 cron | 脚本 |
| `tools/` | `cninfo.py` | 巨潮封装（check/apis/doc/probe/collect/src/dict/zh/columns/card），含文档树缓存，接口文档站免登录；`collect --reuse` 离线复用、`--write-card` 直接落卡、`--full-columns` 关选列；`dict` 抓字段中文名、`zh` 离线重渲染、`columns` 生成 `@column` 选列配置、`card` 按中文字段名离线落卡（幂等） | 脚本 |
| `tools/` | `validate_cadence.py` | 校验 采集节奏.yaml：4 档完整覆盖 20 分组 / 213 字段，auto 档不含登录态与 token 会过期的信源 | 脚本 |
| `tools/` | `run_weekly.sh` | 每周自动任务统一入口（cron 只调它）：企查查周更 + 官网页面指纹；防重入，失败写 `process/weekly/LAST_FAILED` | 脚本 |
| `tools/` | `site_watch.py` | T2 页面指纹检测：官网变了就写入情报库待复核，失败不当作没变 | 脚本 |
| `tools/` | `news_watch.py` | 浏览器版资讯采集：渲染媒体搜索页→过滤→情报库待复核（配合 `news_watch_pw.mjs`） | 脚本 |
| `tools/` | `intel_sink.py` | 采集结果写入情报库的统一出口，复用 intel.py 校验与去重 | 脚本 |
| `config/` | `资讯监测.yaml` | 资讯采集的信源、每家搜索词、必含词、排除规则、增量规则 | 手改 |
| `tools/` | `resolve_entities.py` | 解析友商现行主体与官网，写 `process/entities.yaml`；友商清单不改 | 脚本 |
| `config/` | `页面监测.yaml` | 官网监测页面清单（默认首页，可按友商覆盖） | 手改 |
| `process/` | `qcc/<企业>/` | 企查查原始 JSON 与采集结果报告（已被 `.gitignore` 排除） | 生成物 |
| `process/` | `cninfo/` | 巨潮接口树缓存 `doc_tree.json` 与 probe 原始返回（已被 `.gitignore` 排除） | 生成物 |

**最终产出与过程数据分开**：`output/` 只放交付物（各友商情报卡、情报库条目）；`process/` 放所有可随时重算或清掉的过程数据——
企查查/巨潮原始响应、周更运行态（`weekly/`、`site_watch/`、`news_watch/`）、主体解析产物 `entities.yaml`、两份复核报告。
判据只有一条：**要交给人的成品进 `output/`，中间过程与原始材料进 `process/`**；脚本里的路径常量已按此分开（`OUTPUT` / `PROCESS`），新增脚本照此归位。

**单一真源**：字段与信源的对应关系只写在信源表的 `coverage` 里；字段文件的 `channels` 由脚本反查生成。

脚本按自身位置解析路径（`tools/` 的上一级再进 `config/`、`input/`、`template/`、`output/`、`process/`），所以在任意目录执行结果一致；下文命令默认在 `HRHOT/` 下执行。

## 只保留 Agent 可执行的信源

信源表是给 Agent 自主采集用的，因此：

- **已移除**无法由 Agent 自主执行的信源：线下类（行业交流、产品体验），以及无自助检索入口的应用商店、
  领英、舆情工具/数据、公众号、爱企查、行业技术论坛等。被移除的原渠道标签记在顶层 `excluded_legacy_labels`，
  附原因，便于追溯。
- **保留**需要登录/付费的信源（BOSS直聘、天眼查、脉脉、财新、企查查等）：登录后 Agent 可执行，
  用 `tools/browser_check.py --ids` 复测即可。其中**企查查已改走官方 API**
  （`check_method: api`，CLI 采集、MCP 探索），不再依赖浏览器与反爬博弈，见「API 层」一节。
- **保留**暂时没有稳定公开检索入口的信源（券商研报库、专利库、薪酬报告等）：`search_url: null`，
  `search_note` 写明替代方式（登录后检索、按股票代码定位、`site:` 搜索引擎）。
- 新增信源前先判断：Agent 能不能只靠浏览器/HTTP 完成？不能就不加。

## 快速开始

```bash
cd HRHOT
python3 tools/seed_sources.py                 # 仅首次：生成 config/采集渠道信源.yaml（已存在会拒绝，需 --force）
python3 tools/csv_to_yaml.py                  # 生成 config/竞对信息采集字段.yaml（含 channels）
python3 tools/validate_sources.py --check --csv   # 校验；--csv 可比对 CSV 标签推导

python3 tools/check_sources.py --write        # 可选：HTTP 层实测并回填，报告落 process/信源可用性检查.md
./tools/run_browser_check.sh                  # 可选：浏览器复核（默认 Playwright，无人值守）

npm install -g qcc-agent-cli@1.0.11           # 可选：企查查 API（详见「API 层」）
cp config/.env.example config/.env && chmod 600 config/.env   # 填 QCC_API_KEY 后运行：
python3 tools/qcc.py check
```

日常只改 `config/采集渠道信源.yaml`，改完重跑 `tools/csv_to_yaml.py` 与 `tools/validate_sources.py --check`。

## 信源表结构

```yaml
- id: boss-zhipin              # 稳定主键（小写连字符），改 URL 也不改 id
  name: BOSS直聘               # 唯一显示名
  type: 招聘平台               # 见 dictionary.type
  url: https://www.zhipin.com/                                   # 站点首页
  search_url: https://www.zhipin.com/web/geek/job?query={企业名称}  # 检索入口，代入企业名称
  search_note: null                                              # 无检索入口时的说明
  last_checked: '2026-11-30'   # 最近一次复核日期
  check_result: 需登录         # 可用/需登录/反爬/需JS渲染/可达未确认/不可用/无检索入口
  check_method: browser        # http / browser；browser 结果优先，HTTP 脚本会跳过
  credibility: 3               # 0-5，见 dictionary.credibility_scale
  access: {login: 免登录, cost: 免费, openness: 公开}
  applicability:
    listed: 适用               # 适用 / 部分适用 / 不适用
    non_listed: 适用
    non_listed_flag: true      # 非上市企业信息可获取且值得优先投入
    non_listed_note: 非上市企业无强制披露，招聘页是主要窗口
  reason: 在招岗位反推部门设置、扩招方向与薪资带宽区间。
  legacy_labels: [招聘平台]    # 来源的原表渠道标签，用于追溯
  coverage:                    # 采集定位：能采到的字段（分类/组/字段名）
    - category: 组织与人才结构类
      group: 部门与团队设置
      fields: [一级部门清单（研发、产品、市场、销售、职能等）, 核心事业部/研发中心划分]
  created_at: '2026-11-30'
  updated_at: '2026-11-30'
  deleted: false               # 软删除
  deleted_at: null
```

顶层还有 `excluded_legacy_labels`，记录被排除的原渠道标签与原因：

```yaml
excluded_legacy_labels:
  - {label: 行业交流, reason: 线下访谈，Agent 无法执行，已从信源清单移除}
  - {label: 产品体验, reason: 需人工试用产品并主观判断，Agent 无法执行，已从信源清单移除}
```

口径约定：

- `credibility`：5 法定披露/官方原始记录，4 权威数据库/企业官方一手，3 行业媒体/公开招聘信息/第三方研究，2 二手转述/匿名员工自述，1 传闻/单一匿名线索，0 不可用。
- `access`：`login` 免登录/需登录/不适用（注册与登录视为同一件事，不保留「需注册」）；`cost` 免费/部分收费/收费/不适用；`openness` 公开/半公开/非公开。
- `url` 是站点首页，全局唯一；`search_url` 是检索入口，固定用 `{企业名称}` 占位，没有公开入口时填 null 并在 `search_note` 写明原因。
- `non_listed_flag` 是人工判断，不与 `non_listed` 等值推导；标 true 时 `non_listed` 不能是「不适用」。
- `check_method: browser` 的条目，`check_sources.py` 默认跳过；要覆盖加 `--force-http`。

## 检索入口（search_url）怎么用

信源表的目标是「适用于任何一家企业」。采集时取一个企业名称（如「第四范式」），遍历未删除的信源，
把 `search_url` 里的 `{企业名称}` 替换成该名称，就能逐站打开检索页：

```
BOSS直聘   https://www.zhipin.com/web/geek/job?query=第四范式
企查查     https://www.qcc.com/search?key=第四范式
36氪       https://36kr.com/search/articles/第四范式
企业官网   https://www.bing.com/search?q=第四范式+官网    # 先定位官网域名
```

- 当前 **23 条**有检索入口；其余 1 条（应届生求职网）是页面内 POST 表单，`search_url: null`，步骤写在 `search_note`。
- 占位符统一为 `{企业名称}`，采集器只做一次字符串替换；不要写成 `{企业域名}`——域名不是输入项。
- 个别站点的检索是页面内 **POST 表单**，参数拼不进 URL（GET 传参返回空结果）。例如应届生求职网的宣讲会列表：
  打开 `https://my.yingjiesheng.com/xuanjianghui.html`，在 `input[name=word]` 填入企业名后回车，
  返回公司/学校/时间/地点。这类条目 `search_url` 仍为 `null`，可执行步骤写进 `search_note`。

## 可用性复核

### 1. HTTP 层（check_sources.py）

```bash
python3 tools/check_sources.py              # 只出报告 process/信源可用性检查.md
python3 tools/check_sources.py --write      # 同时回填 check_result / last_checked / check_method=http
python3 tools/check_sources.py --sample 商汤 # 换样本企业
```

| 判定 | 含义 |
|---|---|
| 可用 | 页面返回内容且含样本企业名 |
| 需JS渲染 | HTTP 正常，但结果是前端渲染，脚本看不到内容 |
| 可达未确认 | HTTP 正常但未见样本内容 |
| 需登录 | 跳转登录页 |
| 反爬 | 403/412/418/429 或有验证码/风控提示 |
| 无检索入口 | 没有公开检索地址（`search_url: null`） |

脚本**不执行 JS**，只能做基线；`需JS渲染 / 可达未确认` 必须用浏览器复核。

### 2. 浏览器层（browser_check.py，双引擎）

**关于「要允许远程调试吗」弹窗**：Chrome 144+ 用 `--remote-debugging-port` 连本机 Chrome 时，
每次连接可能弹一次授权，官方还没有「永久允许」选项（上游 issue #825 仍在请求），
所以不适合无人值守。为此提供两个引擎：

| 引擎 | 连接方式 | 授权弹窗 | 适用场景 |
|---|---|---|---|
| `playwright`（默认） | Playwright 管道驱动系统 Chrome | **无** | 定时任务、无人值守、反爬弱的站点 |
| `cdp` | 本机 Chrome 9222 + web-access cdp-proxy | 每次启动可能弹一次 | 需要登录态、反爬强的站点 |

**无人值守（默认 Playwright）**

```bash
./tools/run_browser_check.sh                    # 复核未复核过的条目并回填
./tools/run_browser_check.sh --force --write    # 全量重测
./tools/run_browser_check.sh --ids boss-zhipin,tianyancha,maimai --write   # 登录后复测指定条目
./tools/run_browser_check.sh --headed           # 有窗口，首次登录用（profile: ~/.cache/wa-pw-profile）
```

定时任务示例：

```cron
0 9 * * 1 cd /path/to/HRHOT && ./tools/run_browser_check.sh >> /tmp/wa-check.log 2>&1
```

**高保真（CDP，需点一次「允许」）**

```bash
WA_ENGINE=cdp ./tools/run_browser_check.sh --force --write
WA_ENGINE=cdp ./tools/run_browser_check.sh --ids qcc,zhaopin --force --write
```

wrapper 会自动起独立 profile 的 Chrome（`~/.cache/wa-profile`）与 proxy；登录态留在 profile 里，
下次只需偶尔重新登录。也可以绕过 wrapper 直接调：

```bash
python3 tools/browser_check.py --engine playwright --sample 第四范式 --write
python3 tools/browser_check.py --engine cdp --ids tianyancha --force --write
python3 tools/browser_check.py --wait 10        # 页面慢时加长等待
```

**判定口径**

| 判定 | 含义 |
|---|---|
| 可用 | 页面渲染且命中样本企业 |
| 需登录 | 跳转登录页（登录后应复测） |
| 反爬 | 出现验证码/风控 |
| 可达未确认 | 页面正常但未见样本（可能无收录） |
| 不可用 | 空白/404/加载失败 |

**两个引擎的已知差异**：Playwright 的自动化特征更明显，企查查、智联招聘等会返回
405 / Security Verification，被判「反爬 / 不可用」；这些站点用 CDP（真实 Chrome profile）更准。
BOSS直聘还会识别 Playwright 并把页面跳回 `about:blank`，这类必须走 CDP。
当前 20 条信源有浏览器复核结论（CDP 为主，个别 Playwright），Playwright 适合做日常回归与新信源的初筛。

**登录墙条目（暂缓）**：BOSS直聘、天眼查、脉脉目前没有可用账号，`check_result` 保持「需登录」，
不做进一步验证。等有账号后执行：

```bash
WA_ENGINE=cdp ./tools/run_browser_check.sh --ids boss-zhipin,tianyancha,maimai --force --write
```

登录态保存在 `~/.cache/wa-profile`，之后复用；Cookie 过期再重登即可。

**应届生求职网（混合门槛）**：首页会自动弹登录框，站内职位检索需登录，`q.yingjiesheng.com` 检索页
还会出滑动验证；但**宣讲会列表免登录**，检索是 POST 表单（见「检索入口」一节）。该条目按可用路径
记为 `check_result: 可用`、`access.login: 免登录`，采集时只走宣讲会列表，不要点首页搜索框。

### 3. API 层（企查查 CLI / MCP）

企查查有官方结构化接口，一条信源两种接入形态，**不是二选一**：

| 形态 | 用途 | 凭证 | 上下文成本 |
|---|---|---|---|
| **CLI（主路径）** | 批量采集、cron、落盘 JSON、抽字段写卡 | 本机 `~/.qcc/config.json` | 零（结果只在脚本里） |
| **MCP（探索层）** | 对话里临时查一家企业、探接口与参数 | 同一条 Bearer | 高（工具 schema 常驻每轮） |

`qcc-agent-cli` 本身就是对 MCP 服务 `https://agent.qcc.com/mcp` 的封装（按服务走 `/{server}/stream`），
所以两条路径共用同一凭证与同一份额度；**采集一律走 CLI**，MCP 只在需要人工探索时加载。

**一次性初始化**

```bash
python3 -m pip install -r requirements.txt   # 唯一第三方依赖：PyYAML
                                             # conda 等环境与系统 python3 是两套解释器，装到哪个用哪个跑
npm install -g qcc-agent-cli@1.0.11          # 锁版本，避免 152 个工具 schema 漂移
cp config/.env.example config/.env && chmod 600 config/.env
#   编辑 config/.env，填 QCC_API_KEY（企查查「个人中心-我的 MCP」→ 获取配置）
python3 tools/qcc.py check                   # 校验凭证 + CLI + 连通性，并同步 ~/.qcc/config.json
#   实测 168 个工具：company 16 / risk 38 / operation 36 / ipr 18 / executive 44 / +regulation、case、tender
```

**采集流程**

```bash
python3 tools/qcc.py tools --refresh            # 拉取工具清单 → process/qcc/_tools/tools.json
python3 tools/qcc.py probe --company 北京容联易通信息技术有限公司 \
        --server company --tool get_company_registration_info --param searchKey=北京容联易通信息技术有限公司
        # ↑ 打印 JSON 结构骨架；接口返回是扁平中文键（无 data 包裹），据此填 mapping 的 path
python3 tools/qcc.py collect --company 北京容联易通信息技术有限公司 \
        --reuse --write-card output/情报卡/容联.md
        #   原始 JSON → process/qcc/<企业>/；抽取结果 → process/qcc/<企业>/采集结果.md
        #   --reuse 复用已落盘的 JSON，调 path 时不重复计费
        #   --offline 仅用已缓存 JSON、缺工具的字段跳过、绝不联网（离线补卡/回归用，防误扣费）
        #   --write-card 走 card.py src/set/sync，字段按「中文名」自动对齐卡片字段 ID；
        #   来源按「接口 + 查询词」逐字段登记（如 company?tool=get_company_registration_info&searchKey=…），不再是 qcc.com 首页
        #   报告里的「接口」列给出每个字段来自哪个接口，便于复核与复现
```

映射表里两个可选字段用来整形返回值，避免把整句说明塞进卡片：
`rewrite: [{match: 未发现任何记录, to: 未上市}]`（命中即替换）、
`format: '{融资日期}｜{融资轮次}｜{融资金额}'`（dict 值按模板拼）。
`tool` 必须人工指定——关键词自动匹配会选中语义相邻但错误的接口（「简称」→`verify_company_accuracy`、
「合规情况」→`get_tax_violation`），`qcc.py map` 只作候选提示。

**定时任务**（信源表里 qcc 已是 `check_method: api`，浏览器层会自动跳过它）

```bash
# 每周一 09:10 采集全部友商；日志在 process/qcc/_logs/
10 9 * * 1 cd /home/xiaoming.zhou/myproject/HRHOT && ./tools/run_qcc_collect.sh >> process/qcc/_logs/cron.log 2>&1
```

**MCP（按需加载，勿常驻）**

5 个服务端点合计约 150 个工具 schema，常驻会明显抬高每轮上下文，因此放在补丁里按需加载：

```bash
set -a; . config/.env; set +a               # 仅把 QCC_API_KEY 送进环境，不落任何文件
dsh web --patch ~/.dsh/patches/qcc-mcp.yml  # 补丁内容可用 qcc.py mcp --format dsh 重新生成
```

其他 AI 工具（Cursor / Trae / OpenClaw）用 `python3 tools/qcc.py mcp --format json` 输出配置，
把 `Bearer <QCC_API_KEY>` 换成真实值粘过去即可。

**安全与成本约定**

- `config/.env` 只在本机，600 权限，已被 `.gitignore` 排除；任何脚本不打印密钥、不把密钥放进命令行参数
  （`qcc.py` 是把 `.env` 直接写进 `~/.qcc/config.json`，绕开 `ps`/历史记录）。
- 巨潮的 `access_token` 按平台设计只能走 **query 参数**，等于「完整 URL 本身就是凭据」：不得写进日志、
  不得回显进报错。`cninfo.py` 所有输出都先过 `redact()`。
- 巨潮按接口/按次计费，且需先在控制台订购对应接口（未订购同样返回 401）。调字段前先用
  `cninfo.py doc` / `apis` 把参数摸清——这两个只读文档站、不消耗额度。
- 接口**按调用计费**，不要一家企业刷满 213 字段：映射表只收录企查查确实给得出的结构化字段，
  主观判断类（技术路线、组织层级、技术壁垒等）列在映射表 `out_of_scope`，仍由网页/访谈/年报补。
- `coverage` 是唯一真源，改了信源表仍要重跑 `csv_to_yaml.py` + `validate_sources.py`。

### 4. API 层（巨潮资讯 / 深证信，HTTP）

巨潮资讯网的数据服务平台 `webapi.cninfo.com.cn`（运营方：深圳证券信息有限公司）共 **2081 个**唯一 HTTP 接口（2469 个分类节点）。

**关键前提：友商清单是动态的，巨潮要按「上市 / 非上市」分两轨取数。**

| 轨 | 键 | 覆盖 | 拿到什么 |
|---|---|---|---|
| **上市轨** | `scode` 证券代码 | 2081 个里的绝大多数（`p_stock*`、`p_com_*`、`p_info*`） | 年报级：员工总数+学历+职能结构、营收分产品与毛利、实控人、诉讼处罚金额、招投标、公告原文 |
| **非上市轨** | `cname`/`companyname`，或 `cid` | 仅「大数据包 BIGDATA」39 个 | 招聘、独立 APP、融资历史明细、失信/被执行/开庭、专利软著商标 |

友商一旦上市（如上海安硕信息技术股份有限公司 **300380.SZ**），上市轨立刻生效，能力比非上市轨强一个量级——
「各业务营收占比」「大客户占比」「职能划分」这些项目里最难的字段，只有上市轨给得出。

两轨用**统一社会信用代码**对齐：上市轨的 `p_stock2100.F050V`、`p_com_patent.CRECODE` 与非上市轨的
`p_gsinfo_batch.credit_code` 是同一个值，也与企查查的工商记录一脉相通。判定上市与否用
`p_stock2101`（无必填参数，一次调用拉全市场代码表）。

选型理由与逐接口说明见 [`config/巨潮接口清单.md`](config/巨潮接口清单.md)，机器可读映射见
[`config/巨潮接口映射.yaml`](config/巨潮接口映射.yaml)。

**初始化**

```bash
cp config/.env.example config/.env && chmod 600 config/.env
#   填 CNINFO_ACCESS_KEY / CNINFO_ACCESS_SECRET / CNINFO_ACCESS_TOKEN
#   来源：控制台「个人中心 → 接口认证」
```

**四个命令：查文档不花钱，probe 才计费**

```bash
python3 tools/cninfo.py check            # 验 token（打免费接口 p_stock2100，不计费）+ 拉接口树到 process/cninfo/doc_tree.json
python3 tools/cninfo.py apis --grep 招聘  # 按关键字查接口编码（全站 2081 个，本地缓存）
python3 tools/cninfo.py doc --name p_job # 看完整入参与真实输出字段名（只读文档站，不计费）
python3 tools/cninfo.py probe --name p_gsinfo_batch \
        --param fullname=北京容联易通信息技术有限公司   # 真实调用，原始返回落 process/cninfo/
```

`doc` 走文档站的两个接口（`apiDoc/apiDocTree`、`apiDoc/info?gatewayCode=`），**不校验 token**，
所以接口清单与字段名可离线复现、随便查；`probe` 才是真实数据调用、才消耗额度。

**字段中文名：数据接口只回英文键，中文名要自己落下来**

先澄清一件事：**接口文档的出参表有中文名，但数据接口的响应体里没有**。实测（2026-12-01，安硕 300380）四种拿法都是英文键：

| 尝试 | 结果 |
|---|---|
| `format=json`（默认） | `{"records":[{"F040V":"德恒(北京)律师事务所","SECNAME":"安硕信息"}]}` |
| `format=csv` | 表头 `F040V,SECNAME,` |
| `format=xml` | `<F040V>德恒(北京)律师事务所</F040V>` |
| `format=xlsx` | 单元格 `A1=F007N` |
| `@column=SECNAME,F040V` | 选列生效，键仍是英文 |
| `@column=证券简称,律师事务所` | 返回 200 但 `records:[{}]`，中文列名不认 |

也就是说：**中文名只存在于文档站 `apiDoc/info` 的元数据**（`outputParameter.fieldChineseName`），响应体是按数据库列名生成的，不存在「返回中文」的开关。所以映射不可避免，问题只在于**映射从哪来、读的人要不要查**。

现在的做法：映射自动抓、并且嵌进输出文件，读的人不用反查。

| 文件 | 内容 | 谁读 |
|---|---|---|
| `<组>__<接口>.json` | 接口原样，英文键 | 机器解析、`--reuse` 离线重放、取证核对 |
| `中文数据.json` | **一家企业一份**：全部接口合并，`记录` 以中文字段名为键，`字段` 段自带 `英文键→中文名` | 人读、Agent 读、直接喂 Excel/pandas |
| `采集结果.md` | 该企业的结论与关键表（已汇总） | 快速浏览 |
| `字段字典.json` | 27 个已用接口 / 478 个字段的映射缓存 | 脚本内部，**自动生成、不手写** |
| `_调用参数.json` | 每接口实际入参（已去 token） | 离线重渲染还原可复现 URL |

**只留两版数据**：英文原样 + 中文版（合并成一份）。早先还额外落过逐接口的 `.zh.md`，
现已改成**按需生成**——要表格时 `python3 tools/cninfo.py zh --md`，看完即可删，不常驻。

`中文数据.json` 长这样，字段含义就在文件里，不需要另开字典：

```json
{
 "企业": "上海安硕信息技术股份有限公司",
 "轨": "上市轨",
 "证券代码": "300380",
 "接口": {
  "stock/p_stock2100": {
   "接口名": "公司基本信息",
   "字段": {"F040V": {"名": "律师事务所", "来源": "文档站"}},
   "记录": [{"律师事务所": "德恒(北京)律师事务所", "证券简称": "安硕信息"}]
  }
 }
}
```

`来源` 三种取值：`文档站`（抓自 `fieldChineseName`）、`补充推断(◇)`（文档漏标、按取值判断，14 个）、`文档未标注`（原样显示英文键）。中文名可能有重名，撞车时键写成 `中文名（英文键）` 消歧。

```bash
python3 tools/cninfo.py dict                 # 增量抓字段中文名（免登录、不计费）
python3 tools/cninfo.py dict --force         # 强制重抓（文档改版时用）
python3 tools/cninfo.py dict --all           # 全站 2081 个接口（约 5 分钟，只走文档站）
python3 tools/cninfo.py dict --api p_stock2100   # 看某接口的 英文键 → 中文名
python3 tools/cninfo.py dict --grep 律师      # 反查：哪个接口的哪个键叫「律师事务所」
python3 tools/cninfo.py zh [--company 安硕技术]  # 离线重渲染 中文数据.json（--md 另出逐接口表格）
python3 tools/cninfo.py card [--company 安硕技术] [--dry-run]  # 离线按中文字段名落卡，值没变不重写
```

**选列（`@column`）：只取要用的列，但**不减计费次数****

数据接口支持用 `@column=a,b,c` 只返回指定列。2026-12-01 实测：**只有 `stock/*`（以及 `sysapi/` `cninfo/` `info/` 组）认这个参数，
`bigdata/*` 静默忽略**——发了也不报错，照样返回全列。所以选列对上市轨有效，对非上市轨无效。

`config/巨潮采集列.yaml` 由脚本生成（映射表的 `keys` ∪ 代码里直接读取的列），`collect` 会自动带上：

| 接口 | 选列 | 全列 | 效果 |
|---|---|---|---|
| `p_stock2100` 工商画像 | 16 | 58 | 3.7 KB → 1.0 KB |
| `p_stock2107` 员工结构 | 13 | 19 | 6.2 KB → 3.8 KB |
| `p_stock2102` 高管任职 | 9 | 19 | 57.8 KB → 42.3 KB |
| `p_stock2213` 实控人 | 4 | 16 | 更小 |
| `p_stock2246` 公司诉讼 | 7 | 24 | 76.3 KB → 13.4 KB |
| `p_stock2248` 受处罚 | 6 | 12 | 更小 |

```bash
python3 tools/cninfo.py columns --build   # 由 巨潮接口映射.yaml 的 keys ∪ 代码必需列 生成配置
python3 tools/cninfo.py columns           # 看每接口 选列/全列 与是否支持
python3 tools/cninfo.py collect --company 安硕技术                 # 默认带 @column
python3 tools/cninfo.py collect --company 安硕技术 --full-columns  # 临时取全列
```

三条注意：

1. **省的是流量和解析，不是钱**——一次请求仍算一次调用。要省钱只能少调接口。
2. **代码必需列强制补齐**：`report` / `card_payload` 直接读的列（`CODE_REQUIRED`）即使配置里没有也会自动加上，
   防止「接口 200 但字段变空」的静默事故。实测选列前后写卡 18 个字段、报告正文完全一致。
3. **`@column` 只认英文键**，填中文名返回 200 但记录为空。列名写错同理——`columns --build` 会用字段字典
   与缓存响应对账，拼错的列会被点名。

**实测可用性**（2026-12-01，用安硕信息 300380 当样板）

| 轨 | 可用 | 需购买包时长（415） |
|---|---|---|
| 上市轨（14 个） | **13 个免费可调**：`p_stock2101` `p_stock2100` `p_sysapi1068` `p_stock2107` `p_stock2102` `p_stock2213` `p_stock2246` `p_stock2248` `p_stock2258` `p_com_tendering` `p_com_patent` `p_com_branch` `p_com_socialsecurity` | `p_stock2352` 营收分产品 |
| 非上市轨（8 个） | **6 个免费可调**：`p_regcyright` `p_patent` `p_tm` `p_dishonest` `p_zhixinginfo` `p_notices` | `p_gsinfo_batch`（非上市入口）；另 `p_comnewslist` 403 待补日期参数 |

**能力范围：其他信源拿不到、但巨潮能给的字段**

| 项目字段 | 其他信源的情况 | 巨潮接口 | 适用 |
|---|---|---|---|
| 员工总规模 / 学历 / **职能划分** | 企查查只有「人员规模」区间 | `p_stock2107` | 上市友商 |
| **各业务营收占比** / 分产品毛利 | 无 | `p_stock2352` | 上市友商，**需包时长** |
| **大客户占比** / 核心供应商 | 无 | `p_stock2258`；IPO 期 `p_cninfo5055`/`p_cninfo5054` | 上市友商 |
| 诉讼 / 处罚（带金额与影响判断） | 企查查只有「经营风险」摘要 | `p_stock2246`、`p_stock2248` | 上市友商 |
| 招投标 / 政企合作 | 无 | `p_com_tendering` | 上市友商 |
| 专利 / 软著 / 商标**明细** | 企查查只有「核心专利数量」 | `p_com_patent`、`p_regcyright`、`p_tm` | 两轨都有 |
| 招聘岗位 / 独立 APP / 融资明细 | 无 | `p_job`、`p_APP`、`p_financinghistory` | 非上市轨，需 `cid`（当前受阻） |

**按需采集流程（含人工介入点）**

巨潮是「按需调用」的信源，不参与定时采集。Agent 遇到上表字段缺口时按下面六步走：

1. **判定是否上市**：查本地索引 `process/cninfo/seccode_index.json`（7,406 条，全称→代码）。命中走上市轨，未命中走非上市轨。
2. **验凭证**：`python3 tools/cninfo.py check`。
3. **遇到 `405 token过期` 立即停手**，不要重试、不要换接口凑数、更不要用旧数据或推测值填卡——按第 4 步把这件事实话实说交给用户。
4. **引导人工更新 token**（固定话术，直接发给用户）：

   > 巨潮 API 的访问令牌已过期（有效期 2 小时，无法程序化续期）。
   > 请登录 <https://webapi.cninfo.com.cn/>，进入「个人中心 → 我的凭证」，点「重新获取 Token」，
   > 把新 Token 覆盖到 `config/.env` 的 `CNINFO_ACCESS_TOKEN=`，完成后回我一句，我继续采集。

5. **重跑 check**：返回 `200` 才继续；若是 `415` 说明该接口需购买包时长（不要再去折腾 token），如实告知用户此字段暂时拿不到。
6. **2 小时内完成取证并落卡**：来源登记到接口粒度，不登记平台首页。批量落卡用 `collect --reuse --write-card`（复用 `process/cninfo/` 缓存 JSON，离线跑、不重复计费，自动把上市轨年报级字段写进卡片并逐字段登记接口 URL）：
   `python3 tools/cninfo.py collect --company 安硕技术 --reuse --write-card output/情报卡/安硕技术.md`
   单条来源也可用 `src` 手登：`python3 tools/cninfo.py src --api stock/p_stock2107 --param scode=300380 --card output/情报卡/安硕技术.md --label 员工情况`。
   置信度按数据性质记：只引用接口抽取结果记 4；能锚定年报/公告原文的记 5，并把来源改成公告 URL。原始返回留在 `process/cninfo/`。

> ⚠️ 不要为了一条字段去纠结 token 之外的机制：`402` 是参数没传全（见硬约束 1），`415` 是没买包时长，都和凭证无关。

**四条硬约束**

1. **402 不是签名问题**：报错文案 `缺少必须传输参数 RequestCheckFilter` 里的 `RequestCheckFilter` 是**网关校验器的类名**，把真正的参数名盖掉了。成因是文档里的可选参数没传全——`p_regcyright` 必须带 `page`，`p_stock2258` 必须带 `subid=证券代码`。遇到这类报错要把 `inputParameter` 逐个加上试，别去猜签名。
2. **token 只有 2 小时有效期**：过期返回 `405`，需到「个人中心 → 我的凭证」重新生成；换发接口绑登录态 Cookie，命令行用不了 → **巨潮暂不进 cron**。
3. **返回是 `records[]`**：`path` 写 `records[0].KEY`；与企查查的扁平中文键不同，别混用。
4. **数据质量坑**：高管表含历史记录（在职过滤 `F020C == 1`）；软件公司的「生产人员」口径异常需判读；社保与客户供应商可能返回 0 条空集。
5. **失败不得覆盖成功**：巨潮采集中任何非 200 响应只能写 `*.failed.json`，见 `405` 立即中止；该批次无成功调用时不得重写 `采集结果.md`（2026-12-01 因 token 中途过期冲掉过 3 家数据）。
6. **巨潮按需调用、不接 cron**：其他信源拿不到而巨潮能力范围内时临时取用；token 过期按上面流程引导人工更新，**不得以旧数据、推测值或跳过字段的方式静默降级**，拿不到就如实报缺。

**与企查查的分工**：企查查管非上市友商的主体画像（工商、股东、实控人、资质）；巨潮上市轨管上市友商的
一切公开披露（营收结构、员工结构、诉讼处罚金额、招投标、公告原文）；巨潮非上市轨补企查查没有的
招聘、独立 APP、融资明细与风险分条。三者按企业全称 + 统一社会信用代码对齐。

**已验证 / 未验证**（2026-12-01）

| 项 | 状态 |
|---|---|
| 接口总数（2081）、分类、接口名、入参、输出字段名 | ✅ 实测 |
| 返回结构 = `{resultcode, resultmsg, total, count, records[]}` | ✅ 实测 |
| 错误码 401/402/403/405/415 的真实成因 | ✅ 实测（402 = 参数没传全，非签名） |
| 上市轨 13 个、非上市轨 6 个接口真实返数据 | ✅ 实测 |
| 营收分产品、公告原文（415 需购包时长） | ⏳ 待购买 |
| 非上市轨 `cid` 来源 | ⏳ 依赖 `p_gsinfo_batch`，该接口 415 |

## 增删改查

**新增信源**

1. 先确认 Agent 能执行（网页/登录可完成），线下或纯人工的不要加。
2. 在 `sources` 末尾复制一条记录，改 `id`/`name`/`url`/`search_url`/`reason`。
3. 填 `coverage`：`category`/`group` 必须与字段文件一致，`fields` 写字段名。
4. `created_at`/`updated_at` 写当天。
5. 跑 `python3 tools/csv_to_yaml.py && python3 tools/validate_sources.py --check`。
6. 有 `search_url` 的，跑一次 `check_sources.py` 或 `browser_check.py` 并回填。

**修改 URL / 可信度 / 门槛**

只改信源表 → 重跑生成与校验。字段文件的 `channels` 会自动同步新名称与 URL。

**停用 / 删除**

置 `deleted: true` 并填 `deleted_at`（`coverage` 保留）。重跑后该信源从所有字段的 `channels` 移除。
恢复：置回 `deleted: false`、`deleted_at: null`，再重跑。
彻底移除（如线下类）时，同时把原渠道标签写进 `excluded_legacy_labels`，否则校验会报「标签未覆盖」。

**新增字段**

字段结构只来自 CSV：先在 `竞对信息采集规整表 - Sheet4.csv` 加行，跑 `python3 tools/csv_to_yaml.py`，新字段会以 `channels: []` 出现并在校验里提示，再到信源表补 coverage。

**合并两个信源**

保留一条（URL 唯一），把另一条的 `legacy_labels` 与 `coverage` 合并进来，删除多余记录，重跑。

## 校验与报错

`validate_sources.py` 检查：枚举合法（含 `check_result` / `check_method`）、id/name/url 唯一、URL 格式与 `{企业名称}` 占位、时间戳、软删除一致性、coverage 字段存在、双向引用、字段文件同步；`--csv` 额外提示与 CSV 标签推导的差异；**coverage 人工补源后这类「CSV 推导 X 个信源，coverage 实际 Y 个」属预期差异（不计 error）**，`--check`（不带 `--csv`）为 0 warning。

常见报错：

| 报错 | 处理 |
|---|---|
| `字段文件未同步` | 重跑 `python3 tools/csv_to_yaml.py` |
| `coverage 指向不存在的字段` | 字段被改名/移组：按新路径改 coverage，或先在 CSV 恢复字段 |
| `url 重复` | 两条记录指向同一站点：合并为一条，合并 `legacy_labels` |
| `重复键` | 同一记录里写了两次同名键（YAML 会静默覆盖，这里直接报错） |
| `deleted=true 需填 deleted_at` | 补齐删除日期，或把 deleted 改回 false |
| `标签同时出现在信源与排除清单` | 从 `excluded_legacy_labels` 或 `legacy_labels` 二选一 |
| `legacy_labels 未覆盖渠道标签` | 补信源，或把标签写进 `excluded_legacy_labels` 并写原因 |

## 备注

- 两份报告分工：`process/信源可用性检查.md` 是 HTTP 基线，`process/浏览器复核记录.md` 是真实渲染结论；冲突时以 `check_method: browser` 为准。
- 企业官网、企业校招官网没有固定域名，`url` 为空，靠 Bing 入口定位；字段 `channels` 中 `url: null`。
- `jobui.com` 对脚本访问返回反爬/验证码，浏览器打开通常可用。
- 原表「采集渠道建议」列只用于首次播种与追溯，运行期以信源表为准。

## 情报库（`template/情报库模板.yaml` + `tools/intel.py`）

每条采集到的内容写成**一个独立文件**，按**采集日期分目录**落在 `output/情报库/<YYYY-MM-DD>/<标题>.yaml`（日期取该条情报的 `collected`，即首次入库那天；首次 `add` 时自动建目录）。文件名取该条情报的 `title`：`/` `\` `:` `*` `?` `"` `<` `>` `|` 等跨平台非法字符替换为全角等价字符（`/`→`／`、`:`→`：` 等）、超过 200 字节截断、重名追加 `[id前6位]`；列表/水位线/校验都扫目录（含子目录），没有索引文件要同步。**为什么要分目录**：同一条情报只入一次（按 URL 去重），多次采集只会「当天新增几条」，平铺在一个目录里会越堆越多、看不出这批是哪次采集带回来的、也无法按批次回溯；分日期后 `ls output/情报库/` 就是一条采集时间轴。字段定义、必填与枚举见 `template/情报库模板.yaml`；友商简称以 `config/友商清单.yaml` 为准；来源必须是 `config/采集渠道信源.yaml` 里未删除的信源名；提及字段必须是 `config/竞对信息采集字段.yaml` 里的字段名。

| 命令 | 作用 |
| --- | --- |
| `add --title … --summary … --url … --published … --source … --company … --field …` | 写入一条情报：自动生成「6 位随机码-采集时间戳」编号，按 URL（去 `utm_*`）去重 |
| `review <id> --status 已入库 --note … --reviewer …` | 人工复核；状态非「待复核」时必须填 `--reviewer` |
| `latest --source … [--company …]` | 某信源已入库的最新发布日期，作增量采集水位线 |
| `list [--source --company --status --field] [--json]` | 按条件列出；`--field` 查某卡片字段的候选情报（`--status` 可用逗号写多个），`--json` 供 `card.py` 消费 |
| `show <id> [--json]` | 看一条情报全文；`--json` 供 `card.py src --intel` 读取 |
| `check` | 全库校验（含「是否按采集日期归档」）并按日期统计条数，有错误退出码 1 |
| `repair` | 按 `collected` 把条目归位到对应日期目录、按 `title` 重排文件名，幂等 |

摘要 ≤150 字；发布日期写 `YYYY-MM-DD` 或 `YYYY-MM-DD hh:mm:ss`（信源没有时分秒就只写年月日）；状态取值 待复核 / 已入库 / 已引用 / 已驳回——**已引用** 表示已被某张情报卡作为来源引用（`card.py src --intel` 自动置位），只有 **已入库/已引用** 能被卡片引用。`add` 另有可选 `--collected --topics --tags`。

**什么该进情报库**：有独立原文（标题 + URL + 发布日期）且描述「发生了什么」的信息——媒体资讯、官网变化、巨潮公告/股东会决议/减持·诉讼公告。**企查查、巨潮接口取回的结构化快照不进库**：它们没有原文标题/发布日期，且属稳定属性而非事件，直接在卡片的来源登记表里写接口 URL（见下节）。能定位到公告原文的披露，改登公告 URL 并记置信 5。

**与情报卡的关系**：情报卡字段的「来源引用」是 `[S#]`，对应文末「来源登记表」；表里的 **情报ID** 列回链到本库条目，标题与原文 URL 由条目自动带入。引用入口是 `card.py src <卡> --intel <id>`——只接受 `已入库/已引用` 的条目，引用后自动把该条置为 `已引用`；`card.py check` 会校验每条引用都指向存在且已审核的情报。

```bash
python3 tools/intel.py add --title "…" --summary "…" --url https://… --published 2026-11-30 \
    --source 36氪 --company 容联 --field 融资动态
python3 tools/intel.py check
```

## 友商情报卡（`template/友商情报卡模板.md` + `tools/card.py`）

- `gen_intel_card.py` 由字段 YAML 生成模板；字段增删后重跑，再对已有卡片执行 `card.py upgrade` 补齐缺失字段块（不动已有内容）。
- 每个友商一张卡，默认放 `output/情报卡/<企业>.md`。**更新一律走 `card.py`，不要手改字段区块。**

| 命令 | 作用 |
| --- | --- |
| `init <企业>` | 生成卡片，写入 `created` 与 `created_seal` |
| `src <卡> --id qcc --url … [--excerpt …]` | 登记 API/网页来源（登记表 6 列，情报ID 记 `—`），返回 `[S#]` |
| `src <卡> --intel <情报id>` | 引用已审核情报：自动填情报ID/标题/原文URL，并把该情报置「已引用」；重复引用复用同一 `[S#]` |
| `candidates <卡> <字段ID>` | 列该字段的已审核情报（已入库/已引用），按发布日倒序，并标出已引用的 S# |
| `set <卡> <字段ID> --value … --src S1 --conf 4 --status 已验证` | 原子更新一个字段，旧值自动进「历史」，写更新记录 |
| `stale <卡>` | 列出待刷新总结及其依据材料 |
| `seal <卡> G:C1-G1 [--text …]` | 重写总结后封印（键：`G:分组`、`C:维度`、`T:TOP`、`K:TOP`） |
| `sync <卡>` | 重算完成度、速览、过期标记、`updated`（幂等） |
| `check <卡>` | 只读校验（含来源引用是否指向存在且已审核的情报），有 error 退出码 1，可接 CI |
| `upgrade <卡>` | 按模板补齐字段块；顺带把旧 5 列来源登记表迁到 6 列（补「情报ID」） |

**防僵尸总结**：总结块记录所依据内容的指纹（`based_on`）。字段指纹 = 值+置信度+状态（改核验日期、来源编号不触发）；分组依据其下字段，维度依据其下分组总结，顶层依据各维度总结。依据变化 → 该总结标「⚠️ 待刷新」，头部汇总待刷新数。级联是逐层的：分组总结被重写封印后，维度才会标过期。

**两个日期**：`created` 由 `created_seal` 保护，被改动时 `check` 报 error；`updated` 仅在卡片内容真实变化时由 `sync` 更新。字段表里的日期列为「核验日期」，只表示该字段最近一次核验。

**Agent 固定流程**：`set` → 看输出的待刷新清单 → `stale` 取材料重写 → `seal`。

**由情报落卡的固定流程**（事件类字段）：`candidates <卡> <字段ID>` 看候选 → `src --intel <情报id>` 取 `[S#]`（情报自动变「已引用」）→ `set --src S# --conf …`。不允许手抄 title/URL，也不允许引用 `待复核/已驳回` 的情报；API 类字段（工商、年报数字）不走情报，直接 `src --id qcc|cninfo-api --url <接口URL含查询词>` 登记。

### 总结生成规则与提示词（可维护）

`card.py stale` 会把下面对应的 prompt 连同依据材料一起输出给 Agent；**改规则只改本节**，脚本按 `#### prompt:<键>` 标题加 `text` 代码块读取，不要改标题格式。`check` 会按「格式契约」校验顶层一页结论。

**我方定位**（威胁等级与建议动作的判断基准，须与实际一致）：中关村科金（品牌「得助智能」）——面向政企的企业级大模型技术与应用服务商。

- **产品定位**：以「Agentic AI 平台 + 全场景应用矩阵」交付端到端企业智能，从交付工具转向交付结果；主打大模型与联络中心、音视频的垂类结合，强调金融级合规与私有化交付。
- **核心客群**：第一梯队为金融（银行、保险、证券、财富、消保）；其次制造与交通央国企、汽车、能源、零售电商、政务（公安、医保、公积金、农业）。对象为大中型政企，买单方多为客服、营销、销售、运营、HR 等业务部门加 IT 科技部。
- **主打能力**：① 智能客服与联络中心（智能外呼、文本机器人、会话助手、智能 IVR、5G 视频客服）；② 销售与营销智能化（销售助手、销售陪练、销售质检、GEO、AI 录音工牌与视频工牌等软硬一体）；③ 大模型平台与 MaaS（得助大模型平台、得助 MaaS 聚合主流模型、PowerClaw、数智联络基座、音视频中台）；④ 自研 AI 引擎（ASR、TTS、声纹、OCR、人脸识别、多模态防伪，可单独售卖也可组合进上层产品）；⑤ 金融合规类（智能双录、可回溯管理、远程视频业务办理、智能知识库与写作、问数、审核）。

**完成度口径**：已采集 = 状态为 🟨已采未验 / ✅已验证 / ⚠️存疑 的字段；目标 = 全部字段扣除 ➖不适用；占比 = 已采集 ÷ 目标。头部显示 `87/213 = 40.8%（高优先 40/110 = 36.4%；已验证 30）`，各维度显示 `a/b = p%`。

**层级与依赖**：字段 → 分组要点(G) → 维度结论(C) → 一页结论(T 判断/等级/动作 + K 关键事实)。五大维度速览不用模型：小结取 C 的首句，其余列由脚本计算。

#### prompt:common

```text
通用约束（所有总结适用）：
1. 只使用依据材料中已有的值，不引入外部知识，不推测。
2. 每个论断用 F:Cx-Gx-Fxx 标注字段 ID（脚本会自动转成跳转链接）。
3. 状态为 ⚠️存疑 的字段只能写“待核实”，⬜待采 的字段不得当作事实。
4. 客观陈述，不用“领先”“强大”“显著”等无依据形容词；数字保留原单位和口径。
5. 中文输出，只改总结块正文，不改块两端的注释标记。
```

#### prompt:G

```text
任务：为一个分组写“分组要点”。
输出格式（严格）：
> **分组要点**：
> - {要点1，≤40 字，含 ≥1 个 F:ID}
> - {要点2}
> - {要点3，可省}
规则：
- 2–3 条；按“高优先 → 置信度高 → 核验日期新”排序。
- 只写已采集字段；未采集的不写，不凑条数。
- 本组已采比例 <30% 时，首条写“（样本不足：已采 a/b）”。
- 所有字段均未采集时保持占位，不要生成。
```

#### prompt:C

```text
任务：为一个维度写“维度结论”。输入是本维度各分组要点。
输出格式（严格）：
> **维度结论**：{首句：≤30 字的定性判断，可独立阅读，不含 F:ID，不含“本维度”}。{次句：≤50 字，补充支撑，含 ≥1 个 F:ID}
规则：
- 首句会原样进入顶部“五大维度速览”，必须自带主语和结论。
- 本维度已采比例 <30% 时，首句以“（初步）”开头。
- 只依据本维度分组要点，不跨维度引用。
```

#### prompt:T

```text
任务：写“一页结论”的三行判断。输入是五个维度结论、整体完成度、我方定位。
输出格式（严格，三行，行首为“- ”）：
- **一句话判断**：{友商简称}是{定位，≤15 字}，{最强点，≤20 字}；对我们意味着{影响，≤20 字}。（全句 ≤80 字）
- **威胁等级**：{高|中|低}（依据：{≤40 字，含 ≥1 个 F:ID}）
- **建议动作**：{跟进|对标|预警|无需动作}
威胁等级判据：
- 高：在我方核心客群/主打能力上，有已验证（✅）且我方不具备或明显落后的优势；或近 6 个月有重大动作（融资、标杆客户、产品发布）。
- 中：部分重叠，优势尚未形成对我方的直接压力。
- 低：业务/客群重叠小。
- 信息不足（整体完成度 <30% 或高优先已验证 <5 项）：等级最高写“中”，依据以“信息不足”开头。
建议动作映射：高且有具体可对标差距 → 对标；高且动向不明 → 预警；中 → 跟进；低 → 无需动作。
```

#### prompt:K

```text
任务：选并写 3 条“关键事实”。输入是候选字段清单（stale 输出，已按优先级与置信度排序）和五个维度结论。
输出格式（严格，三行）：
- **关键事实 1**：{事实陈述，≤40 字，含具体数字或名称} → F:Cx-Gx-Fxx
- **关键事实 2**：…
- **关键事实 3**：…
选取规则（依次应用）：
1. 只选候选清单中的字段，一条事实只引用一个字段 ID，陈述必须与字段值一致。
2. 优先选能支撑“威胁等级/建议动作”判断的事实。
3. 3 条尽量来自不同维度；同维度并列时选置信度高、核验日期新的。
4. 候选不足 3 条时，缺的行写“- **关键事实 n**：（待采集，候选不足）”，不要保留 {{ }} 占位（否则无法封印）。
```
