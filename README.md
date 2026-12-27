# DataOps-GuardAgent

[![持续集成与发布](https://github.com/eason20050822/dataops-guard-agent/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/eason20050822/dataops-guard-agent/actions/workflows/deploy-pages.yml)

用中文查订单、客户、营销、流量与售后数据。FastAPI 逐步返回口径、只读 SQL 及下钻证据，React 控制台展示指标和图表。内置 SQLite 合成数仓，无密钥可运行，也可对接兼容 Chat Completions 的模型服务。

[在线问数](https://eason20050822.github.io/dataops-guard-agent/#/ask) · [安全演练](https://eason20050822.github.io/dataops-guard-agent/#/security) · [口径与记忆](https://eason20050822.github.io/dataops-guard-agent/#/knowledge) · [评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval)

[三分钟面试演示](docs/DEMO_SCRIPT.md) · [零基础代码导读](docs/ARCHITECTURE_AND_WALKTHROUGH.md) · [评测与错题复盘](docs/EVAL_AND_REDTEAM_REPORT.md) · [3 套简历 STAR 与 25 道追问](docs/INTERVIEW_PLAYBOOK.md)

华东 2025 年第四季度的实付额增长了 **22.44%**，为什么净 GMV 反而下降了 **16.58%**？

[![工作台实拍。实付增长被退款增量抵消，图表可切换到批次、渠道与退款原因](docs/assets/dashboard.png)](https://eason20050822.github.io/dataops-guard-agent/#/ask)

| 按订单日期归集，单位为元 | 2025 Q3 | 2025 Q4 | 变化 |
|---|---:|---:|---:|
| 非测试用户已支付金额 | 479,652.87 | 587,304.10 | +107,651.23 |
| 已结算退款 | 21,565.07 | 205,166.57 | +183,601.50 |
| 净 GMV | 458,087.80 | 382,137.53 | −75,950.27 |

点「净额拆解」可逐条核对实付和退款如何改变净额。再点「查看分析与行动建议 → 查看对照图」，对比同一季度内 AX-17 的两个批次。E25Q4 有 466 单，376 单发生退款。N25Q4 有 57 单，5 单发生退款。样本大小与发货条件都有差异，这组对照只为排查提供线索。

点「SQL 审计 → 批次与商品」可核算 E25Q4 分摊了多少退款金额。它占当季华东退款额的 **89.18%**。退款原因和批次属于不同分组，同一笔退款会同时出现在两个维度里。

## 可复验的结果

| 项目 | 离线实测 | 范围 |
|---|---|---|
| 同一套 40 题的业务 EX | [v1](https://github.com/eason20050822/dataops-guard-agent/tree/eval-v1) 29/30 → v2 30/30 | 修正 M08 的滚动窗口，安全题另计 |
| 50 题扩展卷的业务 EX | 冷启动 30/35 → 纠偏后 35/35 | 人工确认 5 个新术语，再换时段、地区或维度回访 |
| 双快照口径 | 17/17 | 12 道口径题与 5 道回访题，种子 42、73 |
| 多步归因 | 6/6 | 每题 5 条 SQL，渠道、原因、批次金额对账到分 |
| 安全拦截 | 15/15 | 拦截层、审计编号、拒绝决策、无数据输出同时成立 |
| 受控故障恢复 | 5/5 | 同一条查询分别注入五种故障，两套数仓按月对账 |
| 独立检索保留集 | 首位 17/36 → 27/36，前三 32/36 | [预先锁定排序与题集摘要](https://github.com/eason20050822/dataops-guard-agent/commit/51f83e9e5619dd53a07fdf5c383cee4175bcdb2b)，每题只标一个目标，未使用 SQL 规则补齐 |

这些分数来自固定仿真任务。两组单步对照均为 16/35，完整系统还加入了下钻、指标规则和反馈，不能把全部差距归给检索。该实验没有测量外部模型的通用准确率。

## 三分钟体验

1. 在[工作台](https://eason20050822.github.io/dataops-guard-agent/#/ask)选择「渠道复购」，点「业务口径」核对分子和分母，再按「表格视图」查看底数。
2. 在[安全演练](https://eason20050822.github.io/dataops-guard-agent/#/security)逐条回放测试，比较意图检查、SQL 语法树和敏感列访问的拦截位置。
3. 在[评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval?case=M08)检查日期窗口容易出错的 M08。展开问题即可对照参考答案与实际返回值。

在线版播放由本地代码执行并导出的记录。它不连接私人数据库，不接受密钥，不执行自定义 SQL。浏览器记录的反馈只保存在当前设备。本机版支持自定义提问、SSE、人工确认和持久化 SQL 纠偏。

## 本机运行

需要 Python 3.10+、Node.js 22.12+ 和 npm。推荐 Python 3.11，它额外支持 SQLite 运行时配额。CI 同时测试 3.10 和 3.11。首次安装依赖需联网。合成数仓、检索、问数和评测都可离线运行。

**Windows 一键启动**。在仓库根目录打开 PowerShell，运行下方命令。首次安装依赖，后续复用未变动的环境。启动后自动打开本机工作台，按 `Ctrl+C` 退出。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1
```

[启动脚本](start_local.ps1) 支持 `-NoBrowser` 关闭自动打开浏览器，`-ApiPort 8067 -WebPort 5167` 切换端口。依赖已经完整安装时可用 `-SkipInstall`。

面试前可以先做一次完整自检。脚本启动临时 FastAPI 和 Vite，核对 SSE 五阶段、华东两季净额、四组下钻、隐私拒答、澄清与一次性确认，并验证团队叫法从未知到分渠道返回四行、删除后再次未知。结束时自动关闭两项服务。自检强制使用本地引擎和临时数据库，保留日常演示用的记忆。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1 -SmokeTest
```

**手动启动**。也可在根目录分别运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
npm --prefix frontend ci
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

另开一个终端启动前端。

```powershell
npm --prefix frontend run dev
```

打开[本机工作台](http://127.0.0.1:5173/?live=1&port=8000#/ask)或 [FastAPI 交互文档](http://127.0.0.1:8000/docs)。首次启动会在 `var/` 建立 8 张相互关联的业务表和独立状态库。快照覆盖 2024-01-01 至 2025-12-31，共 75,306 行，均为模拟数据。

Linux 和 macOS 可将上面 Python 路径替换为 `.venv/bin/python`，也可以先运行 `source .venv/bin/activate`。

## 切换具体问法

打开[逐月同比](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X01)就能对照两年的净 GMV。把鼠标移到曲线上会显示本期、基期与变化率。切换[订单退款率同比](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X02)可查看百分点变化。两种图都能导出明细 CSV。[季度留存](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X06)中最后一季只覆盖 10 月和 11 月注册的用户，缺少完整观察期，基期和涨跌留空。

再试一个带有错误前提的问题。[最近 7 天华东净 GMV 为什么下滑？](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X09) 在这份快照中，两个 7 天窗口的净 GMV 分别为 24,952.20 元和 39,573.10 元，实际是增长。末期订单可能仍有退款未入账。切到表格可逐日核对 14 行数据。

示例问题库有 **66 条记录**。6 个首页问题、29 个其他业务基准回放、22 个延伸问题和 6 个澄清后的答案都可直接核对，共 63 个答案。另外 3 个入口会先请你选择口径。可在「示例问题」按编号查找。延伸问题和澄清演示均不参与 50 题计分。

| 先问清楚再执行 | 选项一 | 选项二 |
|---|---|---|
| [C01 华东首单用户客单价](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C01) | 每人只计仓内首笔支付，476.29 元 | 当年首购买家当年全部支付订单，478.83 元 |
| [C02 华北非全额退款订单实付额](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C02) | 保留未退和部分退，102,458.33 元 | 只计部分退款订单的原始实付，2,008.45 元 |
| [C03 华东物流导致的退款](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C03) | 只计登记为履约延迟的退款，186,202.17 元 | 查看四种登记原因，履约延迟占 90.76% |

在本机开启「执行前人工确认」，选择口径后会看到新生成的 SQL。原问题没有执行计划，选择口径后仍需单独确认。

| 经营追问 | 可核对的证据 |
|---|---|
| [Q4 与 Q2 相比增长了多少？](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X11) | 选择「逐月拆解」，只显示 4–6 月和 10–12 月。华东净 GMV 实际下降 16.71%，系统会指出问题预设的增长与数据不符。 |
| [11 月下半段和上月同期比呢？](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X12) | 11 月 15–30 日对照 10 月 15–30 日，两个 16 天的区间共 32 行。净 GMV 从 55,489.60 元增加到 75,025.74 元。 |
| [华东 11 月多了多少订单？](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X13) | 支付订单从 348 单增至 425 单，按渠道核对净增 77 单。 |
| [华东、华南的退款率差距多大？](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X19) | 按区域和月份分别计算退款率。11 月相差 31.37 个百分点，12 月差距缩小至 24.79 个百分点。 |
| [同比、环比同屏核对](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X20) | 华南 11 月净 GMV 同比下降 8.65%，环比下降 4.62%。表格保留了 2024 年 11 月和 2025 年 10 月各自的参考金额。 |
| [含 AX-17](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X15) 与 [仅含 AX-17](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X16) 有何区别？ | 523 单中有 494 单只购买了这款商品，另外 29 单含其他商品。打开 SQL 审计，可查看排除其他商品行的条件。 |

## 用本机问数复核批次

- 分别问「华东 AX-17 E25Q4 批次的订单退款率」和「华东 AX-17 N25Q4 批次的订单退款率」，结果为 80.69% 和 8.77%。分母为包含该明细的支付订单，前者 466 单，后者 57 单。样本规模有差别。
- 问「2025 Q4 华东因质量问题退款金额」，应得到 6,980.97 元。把原因换成「履约延迟」，得到 186,202.17 元。
- 追问「2025 年 12 月的次月留存率」，系统会说明缺少 2026 年 1 月的完整观察期。

## 亲手验证一条记忆

1. 打开本机工作台，保留「召回长期记忆」，问「2025 Q2 华南严选流水是多少？」。在空记忆库中系统会提示补充口径。
2. 选择「纠偏」中的「绑定团队叫法」，输入「严选流水」，选择标准指标「有效 GMV」并保存。系统在本地校验后才会入库。
3. 问「请分渠道看2025 Q4华东的严选流水」。新 SQL 应按华东和第四季度筛选，四个渠道合计 **392,775.57 元**。检查召回记忆和本轮 SQL，可以核对筛选条件已改变。
4. 关闭记忆后重问，或在「口径与记忆」删除绑定，再次提问会回到澄清。普通 SQL 纠偏只在严格等价的问法下复用。

## 复现实验

在仓库根目录激活虚拟环境后执行。

```bash
python -m pytest -q
python -m backend.eval.run_dataops_eval
python -m scripts.export_demo
python -m backend.eval.run_dataops_eval --check
python -m backend.eval.field_regression --check
python -m scripts.export_demo --check
npm --prefix frontend run typecheck
npm --prefix frontend run build
cd frontend
npx playwright install --only-shell chromium
npm run test:e2e
```

每次导出都在空白目录真实重跑。结果、SQL、列顺序和审计判断一致时，`scripts.export_demo` 保留原记录和耗时，重复执行不会因为随机编号导致文件变化。`--check` 只核对，`--refresh` 强制更新录制时间与任务编号。三种方式都不会读取个人记忆库。

[原始 40 题](backend/eval/benchmark_40.json) · [扩展 50 题与独立参考 SQL](backend/eval/benchmark_50.json) · [人工校准样例](backend/eval/feedback_cases.json) · [检索保留集](backend/eval/retrieval_holdout.json) · [逐题结果](backend/eval/results.json) · [评测报告](docs/EVAL_AND_REDTEAM_REPORT.md)

另有 [60 个经营问题回归记录](docs/BUSINESS_REGRESSION.md)。先固定原始问法与旧版输出，再直接读取仿真事实表，用独立 Python 聚合复核金额、人数、百分比和时间窗口。`python -m backend.eval.field_regression --case 28` 可展开单题证据。题目用于开发调试，澄清单列，结果不并入主评测或检索保留集。

在[评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval)底部选择「故障注入 → H03 查看修复」。错误的支付状态让查询返回空结果。对照故障、候选、执行和参考四份 SQL，再切换数仓种子，检查每个月的差额是否都为零。

三个离线组共用受限 SQLite 读取器。程序比较实际结果集，归因题还要对账分组贡献、原因、批次和逐月数据。SQL 修复使用受控故障注入单独测试。上下文长度是可复现的本地估算。这里测量的是确定性业务引擎表现，无法据此推断外部模型的通用效果。

## 接入兼容模型

[五种服务的配置示例与排障指南](docs/MODEL_SETUP.md) 覆盖 OpenAI、DeepSeek、通义千问、智谱 GLM 与 Ollama。仓库测试使用模拟传输和本地 HTTP 替身，未调用外部付费模型。

将 [环境变量模板](.env.example) 复制为根目录的 `.env`。保留 `DATAOPS_LLM_MODE=auto` 且密钥为空时使用本地引擎。填写兼容服务的 `DATAOPS_API_KEY`、`DATAOPS_BASE_URL` 和 `DATAOPS_MODEL` 后重启服务。使用本机 Ollama 时可设 `remote`、`http://127.0.0.1:11434/v1` 和已安装的模型名。

远程模式可能外发问题、公开表结构、经筛选的口径和参考 SQL。不要输入真实个人信息或商业秘密。固定经营归因仍走本机五段对账。远程生成的查询经同一套只读策略验证，错误会明确返回。

## 代码入口

| 模块 | 读代码的起点 |
|---|---|
| 仿真数仓与异常 | [generator.py](backend/warehouse/generator.py) |
| 口径与表关联 | [catalog.py](backend/semantic_layer/catalog.py) · [grounding.py](backend/agent/grounding.py) |
| 五阶段编排与反馈 | [engine.py](backend/agent/engine.py) · [store.py](backend/memory/store.py) |
| SQL 审查、执行与自愈 | [sql.py](backend/guardrails/sql.py) · [execution.py](backend/guardrails/execution.py) · [healing.py](backend/agent/healing.py) |
| 归因与受限统计 | [attribution.py](backend/agent/attribution.py) · [sandbox.py](backend/analysis/sandbox.py) |
| HTTP、SSE、静态回放 | [app.py](backend/api/app.py) · [client.ts](frontend/src/client.ts) · [export_demo.py](scripts/export_demo.py) |

本项目为单机、单用户的合成数据工程演示。没有租户隔离和企业身份认证。请保持后端监听回环地址，勿直接暴露到公网。
