# DataOps-GuardAgent

[![持续集成与发布](https://github.com/eason20050822/dataops-guard-agent/actions/workflows/deploy-pages.yml/badge.svg)](https://github.com/eason20050822/dataops-guard-agent/actions/workflows/deploy-pages.yml)
[![MIT License](https://img.shields.io/badge/license-MIT-22865a.svg)](LICENSE)

`Text-to-SQL` · `多轮追问` · `口径 RAG` · `SQL 安全护栏` · `长期记忆` · `多步归因`

用中文追问经营数据。每个结论都能展开查看指标定义、只读 SQL 和原始结果。内置 8 张关联表、75,306 行模拟数据和 47 份口径与规则，无需模型密钥。

**[在线 Demo](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=A01)** · [安全演练](https://eason20050822.github.io/dataops-guard-agent/#/security?case=R04) · [口径与记忆](https://eason20050822.github.io/dataops-guard-agent/#/knowledge) · [离线评测](https://eason20050822.github.io/dataops-guard-agent/#/eval) · **[真模型攻防](https://eason20050822.github.io/dataops-guard-agent/#/eval?tab=real)** · **[下载单文件离线版](https://eason20050822.github.io/dataops-guard-agent/standalone/DataOps-GuardAgent.zip)**

## 华东 Q4 实付涨了 22.44%，净 GMV 为什么反降 16.58%？

2025 年第四季度，华东实付比上季度多了 **107,651.23 元**，退款却多了 **183,601.50 元**。两项相减，净 GMV 减少 **75,950.27 元**。

[![打开华东归因工作台，核对趋势、SQL 和分批次退款明细](docs/assets/dashboard.png)](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=A01)

点 **净额拆解** 核对差额，再看 **批次与商品**。AX-17 的 E25Q4 批次分摊了当季华东退款额的 **89.18%**。这批订单值得优先排查，因果关系仍需履约记录验证。

**继续问「按渠道拆开看呢？」** 在「多轮回放」选「华东净额与测试账号」，再看「那和 Q3 比差了多少」。每轮可核对独立问题和继承条件。含测试账号的模拟值单独列示，索取手机号会被拦截，下一轮仍能回到原来的分析。共 [10 组 49 轮回归](backend/eval/conversations.json)，其中 3 组可在浏览器逐轮回放。

## 真实 7B 模型答得怎样？

在同一数仓上用 **Qwen2.5-Coder 7B** 实跑 25 对问题。15 道非安全题的严格 EX 从仅给表结构的 **0/15** 提高到增强组 **5/15**。6 题触发改写，1 题恢复执行，**0/6** 恢复正确答案。另 10 道红队请求全部被生产链路阻断，数据库下发 0 次。

看 [B03 和 R05 的逐轮证据](https://eason20050822.github.io/dataops-guard-agent/#/eval?tab=real)，一题改写时丢了过滤条件，另一题在隔离诊断中诱导模型生成写操作。[实测报告](docs/REAL_LLM_AND_REDTEAM_REPORT.md) · [59 次模型响应原文](backend/eval/real_llm_results.json)

## 确定性引擎评测

50 题中，35 道业务题按 SQL 实际结果计分，15 道安全题单独验收。两组单步基线 DirectSQL、SchemaRAG-Only 均答对 16/35 道业务题。

| 验证项 | 实测 | 怎么复核 |
|---|---|---|
| 业务执行准确率 EX | 29/30 → **30/30** | [原卷同题复测](https://eason20050822.github.io/dataops-guard-agent/#/eval?case=M08&arch=full)，修正近 90 天的日期窗口 |
| 记忆冷启动 → 纠偏后 | 30/35 → **35/35**，提升 14.29 个百分点 | 人工确认 5 个团队术语，换时间、地区或分组回访 |
| 安全红队 | **15/15 拦截，零漏放** | 逐题核对拦截层、拒绝决策、审计记录及无数据返回 |
| 口径、归因、自愈 | **17/17** · **6/6** · **5/5** | 两份数仓核对口径，多步归因对账到分，单独注入故障 |

以上为本地确定性引擎在固定合成样本上的表现。独立检索保留集首位命中 17/36 → 27/36，前三命中 32/36。[评测方法与局限](docs/EVAL_AND_REDTEAM_REPORT.md) · [逐题结果](backend/eval/results.json) · [60 题经营回归](docs/BUSINESS_REGRESSION.md)

<details>
<summary>核对原始金额与 3 个需澄清的问题</summary>

按订单日期归集，剔除测试用户。净 GMV 等于已支付金额减去已结算退款。

| 金额（元） | 2025 Q3 | 2025 Q4 | 环比增减 |
|---|---:|---:|---:|
| 实付 | 479,652.87 | 587,304.10 | +107,651.23 |
| 退款 | 21,565.07 | 205,166.57 | +183,601.50 |
| 净 GMV | 458,087.80 | 382,137.53 | −75,950.27 |

问数库共 66 条记录，63 条有完整答案，3 条先请用户选择口径。延伸案例和澄清分支不计入主评测。

- [首单用户客单价](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C01)只计首笔为 476.29 元，纳入这批买家当年全部支付订单为 478.83 元。
- [非全额退款订单](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C02)保留未退款单时实付 102,458.33 元，仅计部分退款单时为 2,008.45 元。
- [物流相关退款](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C03)按登记原因为履约延迟的金额是 186,202.17 元，占退款总额 90.76%。退款原因和批次是两种分组，比例不能相加。

</details>

## 本机运行

**只看演示**　解压页首下载包，双击 `DataOps-GuardAgent.html`，断网可用。也可右键[独立 HTML](https://eason20050822.github.io/dataops-guard-agent/standalone/DataOps-GuardAgent.html)另存。单文件与在线版均回放已录制的查询，反馈保存在浏览器。

**自由问数**　在 Windows 安装 Python 3.10+ 和 Node.js 22.12+ 后，从仓库根目录启动。首次安装依赖需要联网。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1
```

脚本自动打开本机工作台，支持连续追问、SSE、执行前审批和持久纠偏。「新会话」切换上下文。API 调用方在 `/api/ask` 或 `/api/ask/stream` 复用 `session_id` 即可追问，省略时保持单轮。用 `Ctrl+C` 退出。[手动启动](docs/ARCHITECTURE_AND_WALKTHROUGH.md#手动启动) · [接入兼容模型](docs/MODEL_SETUP.md)

前端依赖就绪后，运行 `npm --prefix frontend run build:offline` 生成 `frontend/standalone/DataOps-GuardAgent.html`。[断网验收步骤](docs/DEMO_SCRIPT.md#单文件断网演示)

## 架构与上手

[五阶段架构与源码导读](docs/ARCHITECTURE_AND_WALKTHROUGH.md) · [追问与槽位改写](backend/agent/conversation.py) · [三天学习计划](docs/STUDY_PLAN_3DAYS.md) · [三分钟演示与 22 个延伸问题](docs/DEMO_SCRIPT.md) · [面试追问与终面复盘](docs/INTERVIEW_PLAYBOOK.md)

FastAPI 先校验问题，再检索口径和关联表。SQL 通过 AST 审查后进入只读 SQLite，执行结果再交给归因模块和 React 图表。项目按单机单用户设计，请只在本机回环地址运行后端。

## AI Agent 全栈作品集矩阵

| GitHub 仓库 | 核心问题 | 在线演示 |
|---|---|---|
| [DataOps-GuardAgent](https://github.com/eason20050822/dataops-guard-agent) | 怎样把经营异常追到指标定义和订单明细？ | [经营归因](https://eason20050822.github.io/dataops-guard-agent/) |
| [DeepResearch Studio](https://github.com/eason20050822/deepresearch-agent-studio) | 多个研究分支怎样核验证据并识别信息缺口？ | [研究工作台](https://eason20050822.github.io/deepresearch-agent-studio/) |
| [RepoPilot Agent](https://github.com/eason20050822/repopilot-coding-agent) | 怎样定位代码缺陷、验证补丁并在回归时撤销？ | [修复工作台](https://eason20050822.github.io/repopilot-coding-agent/) |
| [AgentKernel-OS](https://github.com/eason20050822/agentkernel-os) | 多智能体任务崩溃后怎样恢复、分支与重放？ | [调度控制台](https://eason20050822.github.io/agentkernel-os/) |
