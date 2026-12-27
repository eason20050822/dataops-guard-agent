# DataOps-GuardAgent

[在线问数](https://eason20050822.github.io/dataops-guard-agent/#/ask) · [安全演练](https://eason20050822.github.io/dataops-guard-agent/#/security) · [口径与记忆](https://eason20050822.github.io/dataops-guard-agent/#/knowledge) · [评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval)

从一个真实可复算的模拟经营问题开始。华东 2025 年第四季度的实付额增长了 **22.44%**，为什么净 GMV 反而下降了 **16.58%**？

[![工作台实拍。实付增长被退款增量抵消，图表可切换到批次、渠道与退款原因](docs/assets/dashboard.png)](https://eason20050822.github.io/dataops-guard-agent/#/ask)

| 按订单日期归集，单位为元 | 2025 Q3 | 2025 Q4 | 变化 |
|---|---:|---:|---:|
| 非测试用户已支付金额 | 479,652.87 | 587,304.10 | +107,651.23 |
| 已结算退款 | 21,565.07 | 205,166.57 | +183,601.50 |
| 净 GMV | 458,087.80 | 382,137.53 | −75,950.27 |

把右侧「批次」切到明细，能看到 AX-17 的 E25Q4 批次占当季退款额的 **89.18%**。再点下方「SQL 审计」核算金额如何按订单拆分。原因和批次是两种分组，不能把两个占比相加。观察到的相关性只为排查提供线索。

## 三分钟体验

1. 在[工作台](https://eason20050822.github.io/dataops-guard-agent/#/ask)选择「渠道复购」，点「业务口径」核对分子和分母，再按「表格视图」查看底数。
2. 在[安全演练](https://eason20050822.github.io/dataops-guard-agent/#/security)逐条回放测试，比较意图检查、SQL 语法树和敏感列访问的拦截位置。
3. 在[评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval?case=M08)检查日期窗口容易出错的 M08。展开问题即可对照参考答案与实际返回值。

在线版播放由本地代码执行并导出的记录。它不连接私人数据库，不接受密钥，不执行自定义 SQL。浏览器记录的反馈只保存在当前设备。本机版支持自定义提问、SSE、人工确认和持久化 SQL 纠偏。

## 本机运行

需要 Python 3.10+、Node.js 22.12+ 和 npm。首次安装依赖需联网。合成数仓、检索、问数和评测都可离线运行。

Windows PowerShell 在仓库根目录分别运行以下命令。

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

## 复现实验

在仓库根目录激活虚拟环境后执行。

```bash
python -m pytest -q
python -m backend.eval.run_dataops_eval
python -m scripts.export_demo
npm --prefix frontend run typecheck
npm --prefix frontend run build
cd frontend
npx playwright install --only-shell chromium
npm run test:e2e
```

[基准题与独立参考 SQL](backend/eval/benchmark_40.json) · [逐题结果](backend/eval/results.json) · [评测报告](docs/EVAL_AND_REDTEAM_REPORT.md)

三个离线组共用受限 SQLite 读取器。程序比较实际结果集，归因题还要对账分组贡献、原因、批次和逐月数据。SQL 修复使用受控故障注入单独测试。上下文长度是可复现的本地估算。这里测量的是确定性业务引擎表现，无法据此推断外部模型的通用效果。

## 接入兼容模型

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
