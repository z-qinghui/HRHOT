# 巨潮资讯 / 深证信数据接口（HTTP）

> 从 README「可用性复核 → 4. API 层」拆出（2026-12-02）。接口清单 `docs/巨潮接口清单.md`，映射 `config/巨潮接口映射.yaml`，脚本 `tools/cninfo.py`。
> 当前决策：**不购买包时长**（`p_stock2352` 营收分产品、`p_info3085` 公告原文、`p_gsinfo_batch` 不可用），对应字段改走巨潮资讯网公告 PDF / 研报。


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

巨潮是「按需调用」的信源（项目不设定时任务，全部由人工发起）。Agent 遇到上表字段缺口时按下面六步走：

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
2. **token 只有 2 小时有效期**：过期返回 `405`，需到「个人中心 → 我的凭证」重新生成；换发接口绑登录态 Cookie，命令行用不了 → **每次采集前都要人工确认 token 有效**。
3. **返回是 `records[]`**：`path` 写 `records[0].KEY`；与企查查的扁平中文键不同，别混用。
4. **数据质量坑**：高管表含历史记录（在职过滤 `F020C == 1`）；软件公司的「生产人员」口径异常需判读；社保与客户供应商可能返回 0 条空集。
5. **失败不得覆盖成功**：巨潮采集中任何非 200 响应只能写 `*.failed.json`，见 `405` 立即中止；该批次无成功调用时不得重写 `采集结果.md`（2026-12-01 因 token 中途过期冲掉过 3 家数据）。
6. **巨潮按需调用**：其他信源拿不到而巨潮能力范围内时临时取用；token 过期按上面流程引导人工更新，**不得以旧数据、推测值或跳过字段的方式静默降级**，拿不到就如实报缺。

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



---

## 附：Agent 命令速查（原 AGENT.md §3.4）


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

**按需采集工作流（跑前必验 token）**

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

