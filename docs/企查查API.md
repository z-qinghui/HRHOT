# 企查查 API（CLI 采集 / MCP 探索）

> 从 README「可用性复核 → 3. API 层」拆出（2026-12-02）。映射表 `config/企查查工具映射.yaml`，脚本 `tools/qcc.py`。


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

