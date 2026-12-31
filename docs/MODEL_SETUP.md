# 本机问数如何接入模型

**先跑项目可以跳过所有密钥配置。** 默认 `auto` 且 `DATAOPS_API_KEY` 为空时，系统用本地 SQL 编译器执行真实 SQLite 查询。[公开控制台](https://eason20050822.github.io/dataops-guard-agent/#/ask) 只回放已录制结果，切换模型请使用本机版。

复核 7B 结果不需要模型。`python -m backend.eval.real_llm --check` 重放旧版 25 对，`python -m backend.eval.v3.replay --check` 重建 v3 两套题的三组提示、契约判定与配对统计。重新推理需另备匹配的 GGUF 和推理程序。参见[配对实验报告](REAL_LLM_AND_REDTEAM_REPORT.md)与[冻结方案](V3_PROTOCOL.md)。

## 1. 选择运行方式

**想重跑本机 7B 评测时，使用[专用采集命令](REAL_LLM_AND_REDTEAM_REPORT.md#复核-v3)。** 采集器的 HTTP 超时为 240 秒。本次集显实测中，194 次响应有 153 次超过交互适配器 35 秒的请求预算。现场演示建议用默认本地编译器和已归档的 7B 回放。

| 目标 | `DATAOPS_LLM_MODE` | `DATAOPS_API_KEY` | 问数行为 |
|---|---|---|---|
| 可复现的离线演示 | `local` | 留空 | 强制使用本地规则，已有密钥也不会启用远程推理 |
| 默认自动选择 | `auto` | 空或已填 | 为空走本地，填入后选择配置的 Chat Completions 服务 |
| 明确使用兼容服务 | `remote` | 云端必填，本机回环可空 | 请求模型生成 SQL，服务失败会显示错误 |

在仓库根目录用 PowerShell 创建配置副本。已有 `.env` 时保留原文件。

```powershell
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}
```

打开本机 `.env`，参考[配置模板](../.env.example)和下表修改生效的四行，每个变量只保留一个值。**先确认服务商地址，再填写该服务商的密钥。** 切换到 Ollama 时清空原有云端密钥，避免将它发送到本机服务。不要把密钥写进 `VITE_*`、地址、模型名、问题或截图。

[后端配置](../backend/config.py)在启动时读取仓库根目录的 `.env`。同名进程环境变量优先，修改后须重启后端。模板文件本身不会生效。

## 2. 对照服务、地址和模型名

点击服务名称可查看厂商的接口说明。模型名仅为示例，须按账号已开通、所在地域可用且支持非流式 Chat Completions 的文本模型填写。厂商可能调整模型名和参数。

| 服务与官方说明 | `DATAOPS_BASE_URL` | `DATAOPS_MODEL` 示例 |
|---|---|---|
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | `https://api.openai.com/v1` | [`gpt-6-luna`](https://developers.openai.com/api/docs/models/gpt-6-luna) |
| [DeepSeek](https://api-docs.deepseek.com/) | `https://api.deepseek.com` | `deepseek-flash` |
| [通义千问 · 阿里云百炼北京](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope/) | `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| [智谱 GLM · 国内标准接口](https://docs.bigmodel.cn/cn/guide/develop/openai/introduction) | `https://open.bigmodel.cn/api/paas/v4` | `glm-5.4` |
| [本机 Ollama](https://docs.ollama.com/api/openai-compatibility) | `http://127.0.0.1:11434/v1` | [`qwen2.5:7b`](https://ollama.com/library/qwen2.5:7b) |

- **百炼**要将 `{WorkspaceId}` 连同花括号替换为控制台显示的业务空间 ID。非北京地域请复制对应地域的完整兼容模式基础地址，密钥须与地域匹配。[各地域请求地址](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions/)
- **Ollama** 要先启动本机服务，选择已安装的本地模型。项目中 `remote` 表示使用 HTTP 模型适配器，允许回环地址免密钥。若填 `auto` 且不填密钥，仍会使用离线编译器。需要离线推理时避免选择由云端托管的模型。[Ollama 本机与云端调用](https://docs.ollama.com/api/openai-compatibility)
- **旧版 OpenAI 配置**如仍指定 `gpt-4o-mini`，请根据账号可用模型迁移。官方已公布该模型的停用时间。[模型退役清单](https://developers.openai.com/api/docs/deprecations)

[适配器](../backend/llm/client.py)会去掉地址末尾的斜杠、补齐 `/chat/completions`。已填完整接口地址时不会重复追加。公网须用 HTTPS，仅 `localhost`、`127.0.0.1` 和 `[::1]` 允许 HTTP。不要在地址里放令牌、用户名、查询参数或片段。

## 3. 验证配置是否生效

在仓库根目录启动本机服务。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1
```

另开一个 PowerShell 窗口检查当前模式。若启动时指定了 `-ApiPort`，请相应替换下方端口。

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/health' |
    Select-Object status, mode, model, tables, rows
```

1. **只查配置**。`mode=remote` 和预期的 `model` 表明后端已读取配置。健康检查不调用供应商。`-SmokeTest` 则使用临时离线数仓，也无法证明云端鉴权成功。
2. **验证一次实际生成**。这一步可能产生服务商费用。在[本机工作台](http://127.0.0.1:5173/?live=1&port=8000#/ask)的「运行设置」中关闭「召回长期记忆」，启用「执行前人工确认」，问「2025 年按地区看实付 GMV」。在执行前先检查 SQL 的年份、地区、支付状态及测试账号过滤条件。人工确认控制数据库执行，提交问题时可能已经调用模型。
3. **判断实际执行路径**。查看 `POST /api/ask` 的 `mode`、`model`、`status` 字段或 SSE 的最终 `result`。原始 SQL、本地固定归因、已核准的同义查询和已绑定的团队叫法可以直接走本机处理。用默认的华东退款归因题无法验证模型连接。[具体分支](../backend/agent/engine.py)
4. **恢复离线**。将模式改为 `local` 并重启服务。为避免误用，清空不再需要的 `DATAOPS_API_KEY`。离线评测入口也会显式使用本地引擎。[评测入口](../backend/eval/run_dataops_eval.py)

## 4. 外发内容和响应约束

模型请求包含固定的 SQL 生成指令、当前问题、公开表结构、已检索的口径与过滤要求。若开启记忆，可能附带一条相关的已审核 SQL。因执行问题重试时还可能发送上次 SQL 和简化诊断。系统不主动附带结果行、样本数据、用户反馈备注或原始数据库异常。问题及 SQL 字面量本身仍可能含有业务信息，**只使用允许传给所选服务的内容**。[上下文构造](../backend/agent/grounding.py) · [自愈边界](../backend/agent/healing.py)

- 传入 `session_id` 后，模型看到的是本轮改写后的独立问题，其中可能带有之前确定的范围、分组名和过滤条件。会话标识与完整历史不会作为提示发送。[多轮示例](ARCHITECTURE_AND_WALKTHROUGH.md#连问六轮检查一次拦截前后的版本)
- 配置的密钥通过 `Authorization` 请求头发送。后端拒绝包含该凭据的输入。浏览器只连接本机 API。
- 发给模型的是 `stream=false` 请求。页面看到的 SSE 记录由 FastAPI 按五阶段推送。OpenAI 官方接口使用 `max_completion_tokens=2048`，省略 `temperature`，`gpt-6-luna` 另传 `reasoning_effort=none`。[Chat Completions 参数](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) · [Luna 模型支持](https://developers.openai.com/api/docs/models/gpt-6-luna)
- 其他兼容服务使用 `temperature=0` 和 `max_tokens=2048`。部分模型会忽略采样参数，例如 DeepSeek 的思考模式。模型生成仍可能有差异。[DeepSeek 请求参数](https://api-docs.deepseek.com/api/create-chat-completion/)
- 适配器读取 `choices[0].message.content` 中的纯文本 SQL，要求 `finish_reason` 为 `stop` 或未提供。只接受单条 `SELECT` 或非递归 `WITH … SELECT`。响应体上限 64 KiB，SQL 最多 8,000 个字符。生成结果要再次经过 [SQL 审查](../backend/guardrails/sql.py)和[只读执行](../backend/guardrails/execution.py)，语法或执行异常最多触发三轮改写，每轮都可能增加费用。越权拒绝会直接终止。开启「执行前人工确认」后，只执行已核准的 SQL，执行阶段不自行改写。

## 5. 排查常见问题

| 现象 | 优先检查 |
|---|---|
| 修改了配置仍显示 `local` | 确认使用本机页面、编辑的是根目录 `.env`、没有同名进程变量覆盖，并已重启。Ollama 无密钥时显式设 `remote` |
| 服务启动失败 | 检查模式拼写、地址协议、模型名。远程云服务缺少密钥时不能用 `remote` 启动 |
| HTTP 401、403 | 核对服务商、账号开通权限、空间和地域。避免向非目标服务提交原有密钥 |
| HTTP 404、400 | 检查基础路径、模型 ID 及该模型是否接受上述参数。仅提供 Responses 接口的服务不适用 |
| HTTP 429 或超时 | 先核对配额与限流，再检查本地模型是否完成加载。适配器连接超时 5 秒、读超时 30 秒，不自动使用系统代理 |
| 模型返回内容不完整 | 检查有无输出截断、额外解释、工具调用或不受支持的压缩响应。改用可直接输出短 SQL 的模型 |
| SQL 通过检查但数字异常 | 打开「语义契约」核对生效口径、分组、筛选与联表基数。安全审查不会证明业务逻辑正确。未绑定单指标时请手工复核 |

**验证范围**。仓库提供[模拟传输测试](../tests/test_llm.py)和[本机回环 HTTP 测试](../tests/test_compat_service.py)，验证请求格式、凭据边界和修复流程。首次安装开发依赖后，可从根目录执行以下命令复验，无需连接模型提供商。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_llm.py tests/test_compat_service.py
```

厂商地址按官方资料核对，本项目未使用付费密钥实测各账号的云端可用性。[返回项目首页](../README.md)
