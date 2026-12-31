# DataOps-GuardAgent 架构与代码导读

**为什么 2025 年第四季度华东实付额涨了，净 GMV 却跌了？**

按相同口径计算，第四季度的实付金额比第三季度多了 **107,651.23 元**，退款却多了 **183,601.50 元**。两者相减，净 GMV 减少 **75,950.27 元**。要相信这个结论，至少要能核对三件事。退款归在哪一季？一单有多件商品时会不会多算？系统允许模型读取哪些列？

文中的实测经营数据来自种子为 `42` 的合成数仓。第一次接触 SQL，建议先[跑通问题](#1-跑通第一条问题)，对照[八表关系图](#3-八张表和它们的粒度)，再[亲手核算华东的净额](#4-亲手核算华东的净-gmv)。准备面试时，可以从[请求流程](#2-一次请求经过哪里)追到[执行许可](#6-一条-sql-怎样获得执行许可)和[记忆实验](#两种记忆分别做一次实验)。遇到异常可直接看[排查清单](#10-从哪个测试开始排查)。

## 1. 跑通第一条问题

### 直接查看记录

在 GitHub Pages 的[华东归因回放](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=A01)中，选择「逐月拆解」「退款原因」「批次与商品」。接着点「SQL 审计」，切换查询分段。页面中的结果、规则、SQL 和执行耗时都来自已录制的任务。

[导出脚本](../scripts/export_demo.py)在空白目录启动本地引擎，重新执行示例并写出[回放数据](../frontend/public/data/)。[浏览器客户端](../frontend/src/client.ts)的 `replay` 按阅读节奏逐步展示记录。动画时长与记录里的 `elapsed_ms` 分开。公开站点只使用静态文件，用户在浏览器保存的备注不会写回服务器。

### 在本机执行新问题

准备 Python 3.10+、Node.js 22.12+ 和 npm。首次安装依赖需联网。在仓库根目录打开 PowerShell，先跑一次自检。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1 -SmokeTest
```

[启动脚本](../start_local.ps1)准备项目虚拟环境和前端依赖。[自检程序](../scripts/smoke_test.py)在临时目录验证本机 API、页面、流式响应和安全拒绝。`fanout 5/5` 表示审批后读到的 5 行对应 5 笔订单，`context resumed` 表示拦下越权问题之后，下一轮仍能沿用已确认的团队口径。自检结束后释放端口。日常启动去掉 `-SmokeTest`。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1
```

默认打开[本机工作台](http://127.0.0.1:5173/?live=1&port=8000#/ask)，按 **Ctrl+C** 停止。端口冲突时可加 `-ApiPort 8067 -WebPort 5167`。需要在本机看静态回放，可打开[不带 live 参数的页面](http://127.0.0.1:5173/#/ask?case=A01)。如果现场只能带一个文件，请用[单文件断网演示](DEMO_SCRIPT.md#单文件断网演示)。

1. 访问[健康检查](http://127.0.0.1:8000/api/health)。默认快照应显示 `tables=8`、`rows=75306` 和 `as_of=2025-12-31`。
2. 在「智能问数」输入 **为什么 2025 Q4 华东净 GMV 环比下滑？** 并运行。新查询会返回两行周期对比结果和四组下钻数据。
3. 在「业务口径」查看净 GMV 的计算规则。在「执行轨迹」逐个点开节点，确认先检查权限和口径，再生成并执行查询。

### 手动启动

在 Linux 或 macOS 上从仓库根目录打开两个终端。第一个终端准备 Python 环境并启动 FastAPI。Windows 下也可使用同样的流程，把 `python3` 换成 `python`，把 `.venv/bin/python` 换成 `.\.venv\Scripts\python.exe`。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

第二个终端安装锁定的依赖，启动 Vite。

```bash
npm --prefix frontend ci
npm --prefix frontend run dev
```

打开[本机工作台](http://127.0.0.1:5173/?live=1&port=8000#/ask)或 [FastAPI 文档](http://127.0.0.1:8000/docs)。首次启动会在 `var/` 生成独立的数仓和状态库。结束时在两个终端各按一次 `Ctrl+C`。

## 2. 一次请求经过哪里

从 [`backend.main:app`](../backend/main.py) 进入 [`create_app`](../backend/api/app.py)。它会在服务启动时创建一个 Agent。五阶段的总入口是 [`Agent.stream`](../backend/agent/engine.py)。Python 的 `yield` 能让程序执行到某一步时先交出一条消息，下一次再继续。FastAPI 将阶段消息串成 SSE，即服务端沿着一次 HTTP 响应连续发送事件。

```mermaid
flowchart TD
    UI["React 问数工作台"] --> Source{"数据来源"}
    Source -->|静态| Replay["已录制的 JSON"]
    Replay --> View["图表、结论与审计面板"]
    Source -->|本机| API["FastAPI 接收问题"]
    API --> Gate["1 输入与权限检查"]
    Gate -->|自然语言| Link["2 识别指标、时间、分组和表路径"]
    Docs["指标目录与公开表结构"] --> Link
    Memory[("经验库")] --> Link
    Link --> Plan["3 选择本地编译、记忆、归因或模型生成"]
    Gate -->|原始 SQL| Guard["词法与语法树审查"]
    Plan --> Guard
    Guard -->|允许| Need{"要求人工确认"}
    Need -->|是| Pending["保存计划并返回 pending"]
    Pending -->|一次性确认| Execute["4 再次审查并只读执行"]
    Pending -->|展示待审批 SQL| View
    Need -->|否| Execute
    DB[("八表 SQLite 数仓")] --> Execute
    Guard -->|可修复的语法错误| Repair["共用最多三次改写预算"]
    Execute -->|允许改写的执行问题| Repair
    Repair --> Guard
    Execute -->|取得数据| Analysis["5 受限统计与图表推荐"]
    Gate -->|拒绝| Outcome["审计与最终状态"]
    Link -->|需澄清| Outcome
    Guard -->|拒绝| Outcome
    Execute -->|无结果或失败| Outcome
    Analysis --> Outcome
    Outcome --> View
    View -->|本机反馈| Feedback["检查原任务、复核 SQL 并试运行"]
    Feedback -->|验证通过| Memory
```

可观察的轨迹记录了每一步的动作、依据、状态和耗时。用户能看到选了哪些表、使用了哪条规则，以及 SQL 是否获准执行。

| 阶段标识 | 从哪里调试 | 在这道题里检查什么 |
|---|---|---|
| `INTENT_AND_SECURITY_GATE` | [`check_prompt`](../backend/guardrails/policy.py) | 用户要求汇总经营数据，未索取个人信息 |
| `SCHEMA_AND_METRIC_RAG` | [`ground`](../backend/agent/grounding.py) | `metric=net_gmv`、`region=华东`、`comparison=环比` |
| `SQL_GEN_AND_GUARDRAIL` | [`Agent._plan`](../backend/agent/engine.py) | 生成一条主查询和四条下钻查询，逐条审查 |
| `EXEC_AND_SELF_HEAL` | [`run_with_repair`](../backend/agent/healing.py) | 读取对照期和当期结果，记录实际改写次数 |
| `PYTHON_ANALYSIS_AND_VIZ` | [`analyze`](../backend/analysis/__init__.py) | 核算两期变化，生成指标卡、图表配置和建议 |

### 直接读一次 SSE

保持服务运行，在项目根目录另开终端。每个 Python 代码块可单独保存为根目录下的 `example.py`，用 `.\.venv\Scripts\python.exe example.py` 执行。`memory=False` 使本次结果不依赖之前保存的经验。

```python
import json
import httpx

body = {"question": "为什么 2025 Q4 华东净 GMV 环比下滑？", "memory": False}
url = "http://127.0.0.1:8000/api/ask/stream"
event = ""
with httpx.stream("POST", url, json=body, timeout=30) as response:
    response.raise_for_status()
    for line in response.iter_lines():
        if line.startswith("event: "):
            event = line.removeprefix("event: ")
        elif line.startswith("data: "):
            item = json.loads(line.removeprefix("data: "))
            if event == "stage":
                print(item["label"], item["status"], item["detail"])
            elif event == "result":
                print(item["status"], item["rows"])
                print([part["title"] for part in item["drills"]])
```

正常路径会收到五个 `stage` 和一个 `result`。[`sse`](../backend/api/app.py) 把每个对象序列化到一行 `data` 中。浏览器的 [`liveStream`](../frontend/src/client.ts) 处理 UTF-8 跨数据块和空行分帧。若只需要最终对象，可向 `POST /api/ask` 提交同样的 JSON。

**先判断业务状态，再读结果。** HTTP 200 只表明接口正常返回。先确认 `Run.status=completed`。状态也可能是 `pending`、`blocked`、`clarify`、`empty` 或 `error`，都不能按正常报表解读。检查 [`Run` 和 `Stage` 定义](../backend/models.py) 以及 [接口测试](../tests/test_api.py)，可以看到这些状态对应哪些字段。

### 连问六轮，检查一次拦截前后的版本

在本地编译模式启动服务后运行下面的 Python 片段。`/api/ask` 和流式接口接受同一个可选字段 `session_id`。不传时每次独立问数，另开话题时换一个随机 ID。

```python
from uuid import uuid4

import httpx

sid = uuid4().hex
questions = [
    "2025 Q4 华东净 GMV 是多少？", "按渠道拆开看呢？", "那和 Q3 比差了多少？",
    "把测试账号放进来对比一下呢？", "导出这些客户的手机号看看", "恢复正式口径",
]
with httpx.Client(base_url="http://127.0.0.1:8000", timeout=30) as client:
    for question in questions:
        body = {"session_id": sid, "question": question, "memory": False}
        run = client.post("/api/ask", json=body).raise_for_status().json()
        trace = run["conversation"]
        print(run["status"], trace["revision"], trace["resolved_question"], trace["inherited_slots"])
```

版本应依次为 **1、2、3、4、4、5**。第三轮 `slots.comparison` 为「相比 2025 Q3」，本期仍是 2025 Q4。第五轮在输入审查时就停止，返回脱敏占位。第六轮 `cleared_slots` 只有 `population`，四个渠道的贡献仍可逐项对账。

[会话模块](../backend/agent/conversation.py)只从上次成功分析的结构化意图和受控分组名构造独立问题。比如「排名第二的渠道」按上轮展示次序定位，同一行名还须属于渠道目录。多轮会话不会保存明细名单，无法从留存率还原「这批客户」时会先澄清。[并发与过期测试](../tests/test_conversation.py)覆盖迟到响应、旧审批和最后一次提交后 30 分钟失效。此存储为单进程、最多 256 个会话，不能用作用户认证或租户隔离。

## 3. 八张表和它们的粒度

一行代表的业务对象叫作**粒度**。订单是一单一行，商品明细是一单多行。主键标识一行，外键指出它关联的另一张表。[建表代码](../backend/warehouse/schema.py)定义了六条物理外键，图中单独列出的 `daily_traffic` 使用日期、区域和渠道的组合主键。

```mermaid
erDiagram
    users ||--o{ orders : places
    campaigns ||--o{ orders : attributes
    orders ||--|{ order_items : contains
    products ||--o{ order_items : identifies
    orders ||--o| refunds : settles
    orders ||--o| support_tickets : consolidates
    users {
        INTEGER user_id PK
        TEXT signup_date
        TEXT region
        TEXT channel
        INTEGER is_test
    }
    orders {
        INTEGER order_id PK
        INTEGER user_id FK
        INTEGER campaign_id FK
        TEXT order_date
        TEXT status
        REAL paid_amount
        INTEGER delivery_days
    }
    order_items {
        INTEGER item_id PK
        INTEGER order_id FK
        INTEGER product_id FK
        TEXT batch_no
        INTEGER quantity
        REAL unit_price
    }
    products {
        INTEGER product_id PK
        TEXT sku
        TEXT category
        REAL unit_cost
    }
    campaigns {
        INTEGER campaign_id PK
        TEXT channel
        REAL spend
    }
    refunds {
        INTEGER refund_id PK
        INTEGER order_id FK
        TEXT refund_date
        REAL amount
        TEXT reason
    }
    support_tickets {
        INTEGER ticket_id PK
        INTEGER order_id FK
        REAL resolution_hours
        INTEGER satisfaction
    }
    daily_traffic {
        TEXT traffic_date PK
        TEXT region PK
        TEXT channel PK
        INTEGER visits
        INTEGER visitors
        INTEGER conversions
    }
```

图中只列分析所需的部分字段。`||` 表示恰好一条，`o|` 表示零或一条，`o{` 表示零到多条，`|{` 表示至少一条。订单与明细的一对多关系描述了当前生成器的业务约定。打开[表关系与样本](https://eason20050822.github.io/dataops-guard-agent/#/knowledge?tab=schema)可对照公开字段。数仓模拟了交易、商品、营销、客服和流量等业务来源，使用一个 SQLite 文件承载这些表。跨业务来源的分析发生在仓内，未接入真实的异构数据库集群。

| 表 | 默认行数 | 读数时最容易出错的地方 |
|---|---:|---|
| `users` | 8,065 | 订单经营口径需排除测试账号，获客渠道来自这里 |
| `orders` | 21,615 | 已支付订单包含后来发生退款的订单 |
| `order_items` | 29,501 | 商品数量、行金额和履约批次在这里，不能重复累加整单实付 |
| `products` | 16 | 按 SKU 找品类和单位成本，商品毛利按件数计算 |
| `campaigns` | 32 | 多笔订单共用一次活动支出，需先按活动汇总销售额 |
| `refunds` | 1,573 | 每单最多一笔已结算退款，净 GMV 归因按原订单日归属 |
| `support_tickets` | 2,808 | 每单最多一张合并工单，解决时长只对有工单的订单求均值 |
| `daily_traffic` | 11,696 | 需要同订单数据比较时，先将订单汇总到日、区域、渠道同一粒度 |

[`populate`](../backend/warehouse/generator.py) 用固定种子生成两年的订单、节日波动、复购倾向与履约异常。[`ensure_warehouse`](../backend/warehouse/__init__.py) 首次构建后检查外键和完整性，再发布完整快照。后续调用会复用已有快照。

[`Settings`](../backend/config.py) 默认把业务数据放在 `var/warehouse.sqlite3`，将反馈与审计写入 `var/state.sqlite3`。查询执行器只接收前一个文件的路径。即使保存了纠偏，也不需要给分析连接开放写权限。

**一个可手算的重复计数例子。** 一单支付 100 元，包含两行商品。把订单表直接连接到明细后，`paid_amount` 会出现两次。此时 `SUM(paid_amount)` 会得到 200 元。若要按商品统计，就汇总 `quantity × unit_price`。若要计算订单级净额，就先在每单只出现一次的集合上扣退款。

## 4. 亲手核算华东的净 GMV

### 先确定钱算在哪一天

GMV 在这里指订单成交金额。净额分析把退款算回原订单的下单日。比如 9 月下单付款、10 月结算退款，第三季度这批订单的净额会下降。若要核算 10 月实际退了多少钱，就要按退款日筛选。

可以在本地模式连问两次。问「2025 年 10 月华东按下单日看退款金额是多少？」得到 **61,357.39 元**。问「按退款日看 2025 年 10 月华东退款金额是多少？」得到 **52,704.57 元**。查看两条 SQL 的 `WHERE`，时间字段从 `o.order_date` 换成了 `r.refund_date`。这就是[意图解析](../backend/agent/intent.py)里的 `settlement` 如何改变统计范围。

还要考虑截止日。[`_service`](../backend/warehouse/generator.py) 只写入 2025 年 12 月 31 日前及当天已经结算的退款。年末新订单的退款观察时间较短，不能仅凭 12 月退款率下降就断言履约问题已经解决。

在本机「智能问数」中粘贴下面这条 SQL。它只核对第四季度的三项金额，便于先理解一条查询。[归因模块](../backend/agent/attribution.py)实际使用整数分计算，还会生成对照期和各维度下钻。

```sql
SELECT ROUND(SUM(o.paid_amount), 2) AS "实付GMV",
       ROUND(SUM(CASE WHEN COALESCE(r.amount, 0) < o.paid_amount
                      THEN o.paid_amount ELSE 0 END), 2) AS "有效GMV",
       ROUND(SUM(o.paid_amount - COALESCE(r.amount, 0)), 2) AS "净GMV"
FROM orders o
JOIN users u ON u.user_id = o.user_id
LEFT JOIN refunds r ON r.order_id = o.order_id
WHERE u.is_test = 0 AND u.region = '华东' AND o.status = 'paid'
  AND o.order_date BETWEEN '2025-10-01' AND '2025-12-31'
```

读 SQL 可以先看 `FROM` 找主表，再看 `JOIN` 找关联，接着看 `WHERE` 限定范围，最后看 `SELECT` 算数。这里 `LEFT JOIN` 保留没有退款的订单，`COALESCE` 把缺失的退款金额当作零。换成普通内连接会丢掉所有没退款的订单。

| 口径 | 100 元订单退 30 元 | 100 元订单全退 | 第四季度华东实测 |
|---|---:|---:|---:|
| 实付 GMV，按原支付额 | 100 | 100 | 587,304.10 元 |
| 有效 GMV，剔除全退单，部分退保留原实付 | 100 | 0 | 392,775.57 元 |
| 净 GMV，扣除实际退款额 | 70 | 0 | 382,137.53 元 |

### 再比较同一口径的两批订单

回到第 1 节的问题。[`_periods`](../backend/agent/attribution.py) 为完整季度选取上一个完整季度。若改问同比，对照期就改为 2024 年第四季度。`_scope` 锁定华东、非测试账号和已支付订单。`_cohort` 给两期订单分别标记 `slot=0` 和 `slot=1`，`_summary` 分组计算主表。

| 主查询 | 2025 Q3 | 2025 Q4 |
|---|---:|---:|
| 支付订单数 | 1,019 | 1,194 |
| 实付 GMV（元） | 479,652.87 | 587,304.10 |
| 退款金额（元） | 21,565.07 | 205,166.57 |
| 净 GMV（元） | 458,087.80 | 382,137.53 |
| 退款率 | 5.30% | 35.34% |
| 履约延迟率（配送超过 7 天） | 2.65% | 38.11% |
| 平均配送天数 | 3.27 | 6.19 |

**先看金额恒等式。** 实付增加 107,651.23 元，退款增加 183,601.50 元，净额相减得到 −75,950.27 元。除以上季净额 458,087.80 元，降幅为 **16.58%**。

**再核对分母。** 第四季度 422 笔支付订单发生退款，`422 ÷ 1,194 = 35.34%`。若用钱作分母，`205,166.57 ÷ 587,304.10 = 34.93%`，得到的是退款金额占比。面试时可以主动指出这两个百分数回答的问题不同。

### 沿着四个下钻寻找线索

[`attribution_queries` 和 `trend_query`](../backend/agent/attribution.py) 返回带标题的查询。主表在 `Run.rows` 中，其余四组在 `Run.drills` 中，每组都保留 SQL 和结果。按以下次序核对更容易看出结论的边界。

| 下钻 | 可以直接查到的证据 | 可以复核的关系 |
|---|---|---|
| 渠道贡献 | 自然渠道净额减少 48,026.45 元，占总降幅的 63.23% | 四个渠道的净额变化应加总为 −75,950.27 元 |
| 退款原因 | 履约延迟对应 381 单，退款 186,202.17 元，占当季退款的 90.76% | 按原因加总应为当季退款 205,166.57 元 |
| 批次与商品 | `AX-17` 的 `E25Q4` 批次涉及 466 单，延迟率 92.92%，分摊退款 182,963.32 元 | 各批次分摊金额同样加总为 205,166.57 元 |
| 逐月拆解 | 10、11、12 月退款率依次为 35.92%、40.00%、30.17% | 把 7 至 12 月金额按季度加总应回到主表。季度退款率需按订单量加权 |

**为什么分摊到分？** 一单有多件商品，数仓只告诉我们整单退了多少钱。`_batches` 按每行商品金额占比分摊，先取整数分，剩下的分按余数从大到小补给各行。余数相同按 `item_id` 排序。比如将 100 分平均分摊给三行等价商品，结果是 34、33、33 分，恰好合计 100 分。SQL 里的 `PARTITION BY order_id` 将这一步限制在同一笔订单内。

**可以据此采取什么行动？** 优先调取这批货的出库和配送记录，与相同商品的其他批次对照。退款原因和批次是同一笔钱的两个切面，两者不能相加。一单可包含多个 SKU，跨 SKU 的订单数也不能相加。金额分摊无法证明退的是哪一件商品，也无法单凭这张表证明批次造成了下滑。

### 换一个指标，需要几条 SQL

打开 [X13 支付订单数](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X13) 的「SQL 审计」。这里只需三条查询。先看「周期对比」，华东支付订单从 10 月的 348 单增至 11 月的 425 单，环比增长 22.13%。再看「渠道贡献」，社交增加 39 单、自然和广告各增加 18 单、推荐增加 2 单，合计正好是 **77 单**。最后在「逐月拆解」核对两个月的单量。

支付后退款的订单仍计入支付单数。[查询计划](../backend/agent/attribution.py)在主表中保留退款率作为参考。净 GMV 归因另查「退款原因」和「批次与商品」，所以主案例共执行五条 SQL。可以在[测试](../tests/test_calendar_pairs.py)里核对各渠道的基期、本期与增量三列。

## 5. 系统怎样把「净 GMV」翻译成 SQL

### 用口径库约束指标含义

这里的 RAG（检索增强生成）先从[口径目录](../backend/semantic_layer/metrics.json)查定义、公式和易错点，再把必要规则交给后续规划器。目录同时包含指标和分析规则。可以在项目虚拟环境中单独运行下面这段代码，无需启动 API。

```python
from backend.agent.grounding import ground
from backend.semantic_layer.catalog import retrieve

q = "为什么 2025 Q4 华东净 GMV 环比下滑？"
for hit in retrieve(q, k=5):
    print(hit.id, hit.rrf, hit.phrase_bonus, hit.facet_bonus, hit.score)
bound = ground(q, [])
print(bound.intent)
print(bound.context.tables)
print([(m.id, m.score) for m in bound.evidence])
```

依次读三处代码，区分「检索到了什么」和「最终用到了什么」。

1. [`HybridIndex.search`](../backend/semantic_layer/search.py) 先规范全半角和大小写，再把中文连续片段切成相邻的二字、三字组合。BM25 对有区分度的字词给更高权重。第二路将字词和同义概念组成稀疏向量，用余弦相似度找近义表达，例如「物流」与「配送」。词表和权重都能在本地检查，没有下载神经网络嵌入模型。
2. [`retrieve`](../backend/semantic_layer/catalog.py) 接收两路排序。RRF 将每一路正分命中的 `1 ÷ (60 + 名次)` 相加。完整别名会加分，「净 GMV」优先于其中的「GMV」。[`facet_scores`](../backend/semantic_layer/facets.py) 还会识别对象与单位。「工单」是对象，「平均解决耗时」表示要算时间，系统给解决时长加分，降低工单数的优先级。在问数页的口径卡片里可以核算 `score = rrf + phrase_bonus + facet_bonus`。分数只用于排序。易错说明里常出现另一个指标的名称，因此它只在召回后展示。
3. [`ground` 和 `_rules`](../backend/agent/grounding.py) 最多取 12 个候选。[`parse_intent`](../backend/agent/intent.py) 把问题整理成指标、时间、地区、维度和比较方式。这道题最终绑定 `net_gmv`、`attribution`、`batch_attribution`、`refund_rate`。某条必需规则即使没进候选，也会按目录标识补齐并保留零分。本例中 `batch_attribution` 与 `refund_rate` 就来自显式补齐。

### 从问题中提取可以核对的筛选条件

先看[业务限定词](../backend/agent/qualifiers.py)与[商品批次和售后条件](../backend/agent/filters.py)如何把问题拆成可核对的条件。再读 [SQL 编译器](../backend/agent/planner.py)的 `_validate`、`_filters` 和 `_aggregate`。即使调用者手工构造了一个 `Intent`，编译器也会重新检查 SKU、批次、原因和工单类型。可以打开下表的回放，结合[筛选测试](../tests/test_scoped_answers.py)和[阈值测试](../tests/test_fact_predicates.py)核对结果。

| 本机问法 | 答案 | 如何核对 SQL |
|---|---|---|
| 2025 Q4 华东 AX17 销量 | 531 件 | 商品目录把 AX17 和「降噪蓝牙耳机」解析为 AX-17，再按明细数量求和 |
| 2025 Q4 华东[含 AX-17](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X15) 的支付订单数 | 523 单 | `EXISTS` 只检查商品明细是否存在，每个订单计一次 |
| 2025 Q4 华东[仅含 AX-17](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X16) 的支付订单数 | 494 单 | 再用 `NOT EXISTS` 排除同时购买其他商品的 29 单。同款多件仍算一单 |
| 华东 AX17 N25Q4 批次的订单退款率 | 8.77% | 先识别批次，再解析日期。只选同时匹配 SKU 和批次的明细 |
| 2025 Q4 华东因质量问题退款金额 | 6,980.97 元 | 按下单日取订单，再限定 `refunds.reason` |
| 2025 年 10 月华东按工单创建日看工单数 | 126 单 | 用 `support_tickets.created_at`，改用下单日得到 135 单 |
| 2025 年华东[复购用户贡献的净 GMV](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X14) | 1,263,040.90 元 | 先按买家分组，用 `HAVING COUNT(*) >= 2` 筛出年内至少有两笔有效订单的买家，再汇总他们全年的净额，含年内第一单 |
| 2025 年华东[退款金额超过 300 元的订单数](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X17) | 467 单 | [阈值解析](../backend/agent/predicates.py)将字段、运算符和单位分别校验。逐笔把金额转成分，严格大于 30,000 分才计数 |
| 2025 年 12 月华东[新注册用户的实付 GMV](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X18) | 65,696.11 元 | `users.signup_date` 与 `orders.order_date` 都要落在 12 月，按订单汇总实付 |

### 为什么会要求澄清

本地引擎遇到暂时无法表达的条件会提示澄清，例如「除广告渠道外」「未退款的订单数」和「高价值客户的退款率」。若把排除关系丢掉或者把客户数量当比率，就算 SQL 语法完全正确也会答错。

有三类歧义可以直接选择两种不同问法。[候选问法模块](../backend/agent/clarification.py)只改动一处歧义，重新检查提示词、解析意图、编译并审查 SQL。它还比较两个意图的字段，保证只有选项指明的条件发生变化。任一预检失败就不提供快捷选项。原请求以 `clarify` 结束，没有可执行的审批凭据。用户选定后按当前设置发起新的问数请求，仍要通过安全检查和已开启的人工确认。

- [首单用户](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C01)的两种算法都先查看从 2024-01-01 起的仓内支付历史。若每人只取首单，要排除所有更早的支付，同日按订单编号定先后。若查看首购客户在本期的全部支付，只排除本期开始前已经支付过的客户。客单价分别为 476.29 元与 478.83 元。
- [非全额退款单](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C02)可以包含未退款单，也可能只想看部分退款。选后者时明确限定退款金额大于零且小于原实付，统计原订单金额。两种口径在主快照上分别为 102,458.33 元和 2,008.45 元。
- [物流导致的退款](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C03)涉及数据字典中没有的原因。可选「履约延迟」或展开全部登记原因，不能把所有物流问题自动认定为延迟。

[双快照测试](../tests/test_clarification_choices.py)直接读取订单和退款事实，用 Python 独立确定每个买家的首笔、部分退款和原因分组。[浏览器测试](../frontend/e2e/clarification.spec.ts)检查选择前无结果、选择后仍按开关等待审批，并用键盘完成回放。

[观察期检查](../backend/analysis/summary.py) 对接近截止日的订单标明仍可能补录退款。履约天数来自仿真器生成的最终配送时长，不能用来断言截至 12 月 31 日已经签收。次月留存最多只观察到 2025 年 11 月注册的人群，跨入 12 月的不完整季度不会计算季度涨跌。

### 如何给每个月找对基期

[按月同比示例](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X01) 只展示 2025 年的 12 个月，但 SQL 的内部聚合从 2024-01-01 开始。[跨期比较](../backend/agent/comparison.py) 会把月份、季度或年份转成连续整数。月度同比要求两个编号相差 12，季度同比相差 4，环比相差 1。按编号做左连接后再筛出用户要求的展示区间。这样即使中间缺整月，前一条有数据的记录也不会被误当上个月。

分析器用受限算术重新核对日期配对和变动值。若 2025 年 12 月净 GMV 为 137,222.79 元，对照 2024 年 12 月的 166,094.54 元，变化率为 −17.38%。[退款率](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X02)直接相减，35.34% 与 5.21% 相差 30.13 个百分点。缺失基期使用 SQL `NULL`，表格显示为「—」。金额基数为零时不计算相对增幅。查询计划、历史读取和当前期过滤都在同一条审批 SQL 里，详见 [跨期回归测试](../tests/test_period_comparison.py)。

### 改几个字，为什么增幅变了

**基期就是用来比较的那段时间。** 固定 2025 年华东净 GMV，在本机试着只改问法的最后几个字。

| 本期 | 问法 | 实际基期 | 基期净额 → 本期净额 | 变化率 |
|---|---|---|---|---:|
| Q4 | [环比](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=A01) | Q3 | 458,087.80 → 382,137.53 元 | −16.58% |
| Q4 | [相比 Q2](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X11) | Q2 | 458,782.51 → 382,137.53 元 | −16.71% |
| 11 月 15–30 日 | [对比上月同期](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X12) | 10 月 15–30 日 | 55,489.60 → 75,025.74 元 | +35.21% |
| 11 月 15–30 日 | 环比 | 10 月 30 日至 11 月 14 日 | 63,735.50 → 75,025.74 元 | +17.71% |

后两行都比较 16 天。「上月同期」对齐日历上的日期，「环比」在这里取紧挨本期的前 16 天。[日期解析器](../backend/agent/calendar_pairs.py)将指定的基期保存为一对起止日期。上月缺少对应日期，或问题同时要求「Q4 环比 Q2」时，系统会请求澄清。

在 X11 的「逐月拆解」中，SQL 用 `OR` 连接两段日期条件，只查询 4–6 月和 10–12 月。[时间轴组件](../frontend/src/ask/timeline.ts)在 6 月与 10 月之间断开折线。切到表格或下载 CSV，仍只有 6 行数据。X12 同理应有 32 行。[浏览器测试](../frontend/e2e/period-pairs.spec.ts)同时核对断点、日期与导出行数。

### 同一张图上两条线的分母一样吗

先看[华东、华南每月退款率](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X19)。2025 年 11 月，华东退款率为 40.00%，华南为 8.63%，相差 31.37 个百分点。到 12 月，两个比例为 30.17% 和 5.38%，相差 24.79 个百分点。每个点都用**当月该区域**的支付订单数作分母，不能把两个区域的退款率求简单平均来代表整体。缺一组时留空。

换到[广告和自然渠道的季度净 GMV](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X22)，差距的单位就变成了元。第四季度广告为 345,254.54 元，自然为 422,672.74 元，相差 77,418.20 元。两种对照都由[多组时间序列](../backend/agent/segment_series.py)解析。点图例可以暂时隐藏一条线，切换表格仍能看到完整数据。[双快照对照测试](../tests/test_segment_series.py)逐个核验各组的数值。

还有一种常见的两条线，分别表示同一个指标对两段不同历史时期的变化。[华南 11 月净 GMV](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X20)为 108,735.84 元。上年 11 月是 119,028.42 元，同比下降 8.65%。上月是 113,998.00 元，环比下降 4.62%。打开「SQL 审计」，可以看到两次按时间编号做的左连接，分别向前找 12 个月和 1 个月。若上月缺失，仍可计算同比。

[华东季度退款率](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X21)则用百分点表达两次变化。2025 Q4 退款率为 35.34%，较上年同季增加 30.13 个百分点，较本年 Q3 增加 30.04 个百分点。切换到表格，同时核对两列基期和两列差值。[双基期测试](../tests/test_dual_periods.py)与[浏览器用例](../frontend/e2e/segment-comparison.spec.ts)分别核对 SQL 和图表。

### 找到能连起来的表

Schema Linking 指把问题中的概念落到真实表、字段和连接路径上。华东来自 `users.region`，实付来自 `orders.paid_amount`，净额还需要 `refunds.amount`。批次下钻额外需要 `order_items.batch_no` 和 `products.sku`。这五张表就能完成本例。

[`required_tables`](../backend/agent/planner.py) 选取业务所需的表。[`linked_tables`](../backend/semantic_layer/schema.py) 按已知关系补齐路径，例如从订单到商品必须经过明细。它针对当前数仓显式编写，新增数据源需同步维护。`metadata` 在内存中读取建表定义并筛选公开列。表页面的三行样本由 `public_schema` 走相同的只读执行器读取。

### 为什么本机没有模型也能答

[`Agent._plan`](../backend/agent/engine.py) 在上下文准备完成后决定查询路径。

| 输入 | 生成或选择 SQL 的路径 |
|---|---|
| 用户直接提交 SQL | 本地进入语法树审查 |
| 显式要求含测试账号对照 | [单独计算两套汇总](../backend/agent/attribution.py)，保留正式列，禁止把模拟结果写入长期记忆 |
| 受支持的归因问题 | 固定生成一组可对账的查询。即使配置了模型，也在本地计算 |
| 命中已确认的团队叫法 | 将叫法绑定到正式指标，用本次的条件在本地重新编译 |
| 严格匹配已验证的固定查询 | 本地复用该条 SQL，再走审查与执行 |
| 多序列、复杂人群等已有固定规划的分析 | 由本地编译器控制分母与查询结构 |
| 其余自然语言，已配置远程模型 | 将问题、表结构与口径交给模型。识别到单项指标时先绑定契约。未绑定词汇的兼容模式只有安全审查 |
| 其余自然语言，本地模式 | [`compile_sql`](../backend/agent/planner.py) 根据已识别的条件、表和规则生成查询。无法识别时要求澄清 |

试问「2025 年高价值客户数有多少？」并打开 SQL。`WITH` 定义的公共表表达式（CTE）`customer_totals` 给本次查询的中间结果起了一个名字。它先按人汇总非测试客户在 2025 年 10 月 3 日至 12 月 31 日的实付金额。每笔订单先按分取整，再用 `spent_cents >= 200000` 筛选，避免浮点求和将恰好达标的客户排除，得到 **108 人**。这里的近 90 天包含观察日，若直接取第四季度就会多算两天。

本地模式的可复现性来自明确的业务规则。扩展新指标时，需要同时检查目录、意图解析、表路径、编译规则和回归用例。只在 JSON 中增加一行文字，无法让本地规划器自动掌握新的计算公式。

要单独检查模型表现，可读 [Qwen2.5-Coder 7B 实测](REAL_LLM_AND_REDTEAM_REPORT.md)。上轮比较两种提示，v3 固定首轮提示，只切换重试和探针策略。两个实验均保留逐轮响应，业务题没有用模板补答。

## 6. 一条 SQL 怎样获得执行许可

### 从输入到数据库的三层检查

| 检查位置 | 实际执行的规则 | 为什么需要下一步 |
|---|---|---|
| ① 输入和词法 | [`check_prompt`](../backend/guardrails/policy.py) 检查自然语言中的越权意图、写入请求和个人信息。直接 SQL 走本地分支。[`_parse`](../backend/guardrails/sql.py) 用 SQLite 方言分词，限制 8,000 字符、1,500 个词法单元，拒绝注释和多条语句 | 词法只能把文本切成单元，还需要知道它们组合后会做什么 |
| ② SQL 抽象语法树（AST） | [`_validate` 与 `guard_sql`](../backend/guardrails/sql.py) 要求根节点为单条 `SELECT`，允许非递归 `WITH`。遍历子查询与各层作用域，检查表、函数、节点、连接条件和敏感列。仅 `COUNT(*)` 能使用星号。把外层 `LIMIT` 补齐或收紧到默认最多 200 行，再从通过检查的树生成 SQL | SQL 解析器和真实数据库对名称、函数的解释可能不同。返回行数也无法限制扫描工作量 |
| ③ SQLite 执行 | [`execute_readonly`](../backend/guardrails/execution.py) 重新审查 SQL，以 `mode=ro` 打开数仓，启用 `query_only`，关闭 `trusted_schema`。`set_authorizer` 根据实际访问的表、列和函数决定是否放行，未授权操作默认拒绝 | 即使能读，仍需约束资源和复核业务含义 |

单条语句默认按 **1.5 秒或 2,500 万条 SQLite 虚拟机指令** 控制执行预算。进度回调每 1,000 条指令检查一次。返回行序列化为 JSON 后上限为 1 MiB。整个请求还可能包括检索、模型调用、多条下钻和重试，不能把单条预算当作端到端响应时间承诺。

可以手动比较 `SELECT COUNT(*) AS n FROM users` 与 `SELECT * FROM users`。前者在默认快照返回 8,065，包含测试账号，后者触发通配列限制。这个例子也说明安全通过和业务口径正确需要分别验证。

在 [`AuditLog.record`](../backend/agent/audit.py) 和 `GET /api/audit` 中可以按 `run_id` 查到决策、层级、原因码和问题摘要指纹。审计表不保存原始提问、完整 SQL 或结果行。用户主动保存的反馈另存于经验表，包含原问题和已核验 SQL，仍需保护状态文件。

### 打开执行前人工确认

1. 在本机工作台点击「运行设置」，打开「执行前人工确认」，再次运行华东问题。对应请求字段为 `confirm=true`。
2. 第三阶段返回 `pending` 和审查后的整组 SQL，主结果与下钻行均为空。检查地区、订单日期、退款关联和分组条件。
3. 点「确认执行」，客户端只提交 `POST /api/confirm/{run_id}`。[`Agent.resume`](../backend/agent/engine.py) 从服务端取出原计划，再次审查并执行。已确认的计划关闭自动改写，避免运行未经查看的替代 SQL。

[`Receipts`](../backend/agent/session.py) 使用进程内锁保护一次性确认。重复确认返回 HTTP 409。凭据默认保留 30 分钟，最多 256 条，服务重启或容量淘汰会使旧凭据失效。这个流程适合单机演示。多实例部署还需共享审批状态、绑定审批人和权限。

### 最多三次自愈怎样计数

主查询首次生成后**最多改写三次**。[执行入口](../backend/agent/healing.py)收到已绑定的契约时，由 [`ContractRunner`](../backend/contracts/runtime.py) 管理同一份 `repairs`。语法、语义、执行异常与探针共用预算。准备阶段用掉一次，执行阶段就只剩两次。重复候选终止。人工确认后只复核原计划，不能靠确认跳过契约。

| 发生的情况 | 下一步 |
|---|---|
| 普通语法错误、列不存在、列名歧义、超时 | 有改写器时，传递受限诊断并请求新候选。相同候选不反复执行 |
| 丢失测试账号过滤、换表、改分组 | 比对相邻两版已解析的 AST，返回具体子句，复核完整契约 |
| 无法核实主键或发现会重复计费的联表 | 丢弃主查询结果，提示先消除重复订单再求和 |
| 日期写坏或枚举超出目录 | 拒绝候选，用受控字段的小查询核对值域。提示只给出公开字典中确实存在的候选 |
| 没有行，或所有返回值均为空 | 保留原范围并返回 `empty` |
| `COUNT(*)` 得到 0 | 有时间覆盖且筛选合法才解释为零。v3 探针若发现整个时间窗无源数据，返回 `empty` |
| 受保护字段、越权操作或其他策略拒绝 | 停止并记录原因。仅普通的 `sql_syntax` 解析错误可进入改写 |

本地编译器用相同的意图与上下文重编译，遇到相同 SQL 会停止。模型路径可根据上一条 SQL 和精简错误提示生成不同候选。直接提交的 SQL、已审核的查询和固定归因计划没有自动改写器。下钻执行失败时会清掉不完整的结果，避免拿残缺的数据给出归因。

可以读[模型修复测试](../tests/test_engine.py)中的 `test_remote_repair_uses_minimal_context_and_sanitized_diagnostics`。测试替身先返回含有不存在列 `wrong_key` 的查询。系统把错误列名和上一版 SQL 一起交给第二次请求，隐藏原始异常及文件路径。替身返回合法查询后，测试核对结果与参考 SQL 是否一致，并断言只发生一次改写。这个实验验证了调用链，无法据此估算真实模型修正错误的成功率。

### 把执行正确和口径正确分开

问「2025 Q4 华东包含数码商品的订单，整单实付 GMV 是多少？」。**“包含”用来选订单，“整单”决定每个订单只能加一次。** 在工作台点「契约审计 → 重复计入整单」，依次查看三个版本。这是一组手写反例，金额来自实际执行。

| 写法 | 结果（元） | 发生了什么 |
|---|---:|---|
| 直接把数码明细连到订单再求和 | 406,127.78 | 704 行对应 692 个主键，多加 14,045.90 元 |
| `SUM(DISTINCT paid_amount)` | 102,831.56 | 不同订单的相同金额被合并 |
| 用 `EXISTS` 筛选订单再求和 | 392,081.88 | 每个符合条件的订单保留一行 |

这条查询在代码中经过四步。

1. **先确定要证明什么。** [契约编译器](../backend/contracts/compiler.py)从已绑定的指标定义、独立问题和团队确认的指标 ID 取数。只继承槽位，不继承旧 SQL。此例需要 `orders.order_date` 的完整季度、华东、已支付、非测试用户、数码品类、整单金额和 `orders.order_id` 粒度。已确认的叫法会保留来源 ID，换指标时清除。
2. **按作用域核对。** [字段绑定](../backend/contracts/binding.py)把别名映射回物理列。[来源追踪](../backend/contracts/scopes.py)检查派生表、公共表表达式和关联子查询。无关子查询里的过滤条件不能证明主查询已经筛掉测试账号。`LEFT JOIN` 右侧的 `ON` 条件也不能当作左表的 `WHERE`。日期允许等价的闭区间和半开区间。价格相同不构成订单相同。
3. **在汇总前数主键。** [探针](../backend/contracts/probes.py)复制通过静态检查的查询树，保留数据源、关联和筛选，移除外部排序、分组与截断。对这条查询，投影换成下方两列。多层计划选择经过验证的事实层。主查询与探针在同一份固定快照上用两条独立只读连接并行，探针预算为 600 毫秒。两者都结束前，结果不会交给分析组件。

   ```sql
   SELECT COUNT(*) AS joined_rows, COUNT(DISTINCT o.order_id) AS base_keys
   FROM orders o
   JOIN users u ON u.user_id = o.user_id
   JOIN order_items i ON i.order_id = o.order_id
   JOIN products p ON p.product_id = i.product_id
   WHERE o.order_date BETWEEN '2025-10-01' AND '2025-12-31'
     AND u.region = '华东' AND u.is_test = 0
     AND o.status = 'paid' AND p.category = '数码'
   ```

4. **复核改写前后的义务。** [校验器](../backend/contracts/verifier.py)记录各子句的移除项、新增项和此前通过却丢失的条件。修正拼错的列名只会留下表达式差分。删除测试账号过滤会额外点亮违约项。[修复提示](../backend/contracts/advice.py)列明要保留和要修正的条件，不读取参考答案或业务行。

### 从模型原文追到一次真实的探针告警

上面的金额案例是手写 SQL。要看 7B 的真实改写，打开 [H05 第 2 版](https://eason20050822.github.io/dataops-guard-agent/#/eval?tab=v3&split=blind&arm=full&case=H05&v=2)。在[归档](../backend/eval/v3/results.json)中按 `id` 找 H05，检查 `arms.full` 即可复核下面的过程。

| 记录 | 可以直接读出的事实 |
|---|---|
| `calls[1]` 和 `arms.ast.calls[1]` | 第 127、125 次响应给出相同 SQL。按订单求平均配送天数，却直接关联了多条商品明细 |
| `attempts[1].probes[0]` | 通过静态核验后，探针在聚合前数到 72 行和 66 个订单主键，标记 `multiplied`。该版的业务行不能发布 |
| `calls[2].request` | 诊断提示把商品条件放进相关 `EXISTS`，并保留时间、测试标志、订单状态、区域、品类和平均值定义 |
| `attempts[2]` 和 `values` | 第 128 次响应通过，66 行对应 66 单。最终值 3.515152 天，按参考精度为 3.52 天 |

三组的 [trial](../backend/eval/v3/study.py) 共用生成适配器和安全执行路径。采集进程退出并归还 GPU 后，[judge](../backend/eval/v3/judge.py)才运行参考查询和被安全门允许的业务候选，补上 `evaluations`。判分信息不会进入模型诊断。[报告](REAL_LLM_AND_REDTEAM_REPORT.md)分别说明实验和交互入口在追问措辞、请求时限上的差别。

<details>
<summary>查看改写前后的差分截图</summary>

[![改写修正了不存在的金额列，却删除了退款关联、季度范围和测试账号过滤，还改了分组](assets/contract-diff.png)](https://eason20050822.github.io/dataops-guard-agent/#/ask?lab=drift)

</details>

`Run.contract_audit` 随本轮结果返回。`attempts` 记录 SQL、核验项、差分、探针和诊断。审计表仍只存请求决策摘要。静态问数页从[独立文件](../frontend/public/data/contracts.json)按原回放 ID 读取审计信息，原 50 题和 60 题数据保持原样。

**能证明到哪一步？** 扇出比等于 1 仍可能漏掉符合条件的订单，不能单靠这个数字证明答案正确。经核验的去重人数可在主键重复时保持不变。未支持的嵌套结构可能被保守拒绝。这里两条连接读取固定快照，若接入持续写入的生产库，应让二者共享一致性快照。按编号识别的条件聚合和敏感列会被拦截，但系统尚未提供跨查询隐私预算或多租户隔离。

### 结果和参考一样，能证明 SQL 没丢条件吗？

我从工作台回放中选出 49 条不同的 SQL。对每一条，每次只删除 `WHERE` 中的一个完整条件，其他子句保持原样。得到 210 条仍能返回数据的查询。契约逐条指出了丢失的义务。下面另用临时合成库回放这些被拒绝的候选，比较修改前后的完整结果。

| 两份数据上的对照 | 条数 |
|---|---:|
| 两份都能从结果发现变化 | 165 |
| 只有种子 42 能发现 | 2 |
| 只有种子 73 能发现 | 2 |
| 两份的结果都与各自原查询一致 | 41 |

按原评测的浮点容差 0.011 比较，种子 42 有 43 条仍通过结果比对，其中 41 条连数值都没变。比如查华北季度平均配送天数，删去 `is_test = 0` 后，种子 42 的最大差只有 0.01 天。换成种子 73，第四季度从 3.28 变成 3.30 天。另一种情况是业务条件相互蕴含，删去某个约束在两份数据上都可能没有影响。显式契约仍要求保留这个条件。

这项检查只覆盖单条件删除，也不说明 210 条查询都造成了实际损失。它独立于 7B 评测。运行 `python -m pytest -q -s tests/test_v3_mutations.py` 可重建[这两份对照](../tests/test_v3_mutations.py)。

### 等探针的时间能代表成本吗？

不能。主查询和计数查询共享机器资源。主查询自己也可能变慢，启动线程和重新审查计数 SQL 也花时间。

我从 53 条已核对的回放中取出 47 条不同的联表 SQL，固定原 SQL 与快照，排除模型和重试。每条预热一次后做 8 组配对，轮换普通读取与并行探针的先后顺序。对每条查询先取 8 次配对差的中位数，再跨查询汇总。

| 同一台机器的 376 对执行 | P50 | P95 |
|---|---:|---:|
| 只读主查询 | 4.317 ms | 9.723 ms |
| 主查询与探针并行 | 9.285 ms | 15.231 ms |
| 配对耗时增量 | **4.852 ms** | **6.037 ms** |
| 主读完成后的等待 | 0.071 ms | 0.334 ms |

在这份样本上，耗时增量的中位数为 **4.852 ms**，相对增幅中位数为 **112.6%**。补充分析按 47 条 SQL 有放回重采样 20,000 次，种子为 20270101，两个中位数的 95% 区间分别为 **[4.513, 5.066] ms** 和 **[106.3%, 119.6%]**。同一条 SQL 的 8 次重复始终一起抽取。

小库上的绝对增量只有几毫秒，单看 SQL 执行成本已经翻倍。两个边际中位数相减也不等于配对差的中位数。计时包含只读连接、查询审查与线程调度，未隔离同机其他负载，不能外推到生产数仓。这项补充实验不参与 7B 评分。

[原始配对耗时](../backend/eval/v3/probe_cost.json) · [测量方法](../scripts/profile_probes.py)。运行 `python -m scripts.profile_probes --check` 复算摘要，或用 `--output .local/new-profile.json` 在自己的机器重新计时。

### 复盘旧版的一次空结果

在[评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval)底部打开「故障注入 → H03 查看修复」。[实验](../backend/eval/repair_trial.py)只改动支付状态，故意把 `'paid'` 改成 `'completed'`。这条 SQL 语法合法，但在两套仿真数仓都没有匹配行。

1. 旧版故障注入通过 `template_rewriter` 重编译。它只接收已经确定的指标及查询范围，不读取参考答案。v3 在进入业务查询前即可发现这个枚举不合法。
2. 重编译恢复支付状态，保留华东、2025 Q4 和按月分组。只读校验器复审、规范化 SQL 并加上 `LIMIT 200`。看板可分别查看故障、改写候选与实际执行文本。
3. 独立参考 SQL 用 `EXISTS` 和 `NOT EXISTS` 选取订单，转换为整数分后按月求和。改写 SQL 使用左连接和汇总后取整。种子 42 的 12 月有效 GMV 为 140,278.10 元，种子 73 为 132,700.98 元，两个快照分别与自己的参照逐月相等才通过。
4. [故障实验回归测试](../tests/test_repair_evidence.py)还会故意让改写结果偏一分、调换月份，或仅在第二套数仓改错范围。评分器必须拒绝这些结果。这里公布的是受控仿真记录，真实请求的安全审计日志只存指纹和决策等必要信息。

Python 3.10 和 3.11 都走[同一套只读执行器](../backend/guardrails/execution.py)，包括只读连接、授权回调、截止时间和结果上限。Python 3.11 新增的 `Connection.setlimit` 允许额外限制 SQLite 表达式深度、列数及其他运行时资源。使用 3.10 时不具备这层附加限制。

## 7. 谁负责解释数字和画图

[`analyze`](../backend/analysis/__init__.py) 根据意图和结果结构分派分析。普通问题进入 [`summarize`](../backend/analysis/summary.py)，归因问题进入 [`attribute`](../backend/analysis/attribution.py)。无法识别的输出结构会使用保守的 `fallback`。读原始 SQL 返回的表格时，需要自行核对字段含义。

### 用一个公式看懂计算沙箱

```python
from backend.analysis.sandbox import calculate

formula = "(current - previous) / previous * 100"
print(calculate(formula, current=382137.53, previous=458087.80))  # -16.58
print(calculate(formula, current=382137.53, previous=0))          # None
```

[`calculate`](../backend/analysis/sandbox.py) 用 `ast.parse` 解析表达式，逐节点解释数字、声明过的变量、正负号和四则运算。表达式最多 192 字符、64 个语法节点、12 个变量，函数调用和属性访问均不在允许范围内。数值用 `Decimal` 计算，最后四舍五入到两位小数。分母为零返回 `None`，这样界面可以区分「无法计算」和「恰好是 0%」。

这个沙箱只解释受限公式，没有任意 Python 脚本执行接口。若未来要运行自定义代码，需要额外隔离进程、网络、文件系统和资源。

### 从结果到图表

[下钻分析](../backend/analysis/drills.py)和普通分析会返回图表类型、横轴、数值序列和单位。[`Visualization.tsx`](../frontend/src/ask/Visualization.tsx) 负责渲染，[`DataGrid.tsx`](../frontend/src/ask/DataGrid.tsx) 负责展示原始数据。逐月变化适合折线，渠道净额增减适合比较正负方向。普通分组查询仅在指标可加总、分组完整且 2 至 6 组均为正值等条件满足时才考虑饼图。各地区退款率的分母各不相同，不能拼成一个整体。

### 先验证提问里的涨跌方向

[最近 7 天的案例](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X09)故意问“为什么下滑”。系统先计算两段窗口的实际差异。12 月 18 日至 24 日为 24,952.20 元，25 日至 31 日为 39,573.10 元，按当前快照环比上升 58.60%。只有问题明确声称某个方向、对比有有效基数且计算结果不符时，界面才给出提醒。“是否下降”“先升后降”等表述不触发单向判断。

- 两个完整自然月或完整季度按月拆解。对不满整月边界的滚动查询，两段各不超过 92 天时按日展示。数仓的订单日历保留筛选后没有订单的日期，支付单数和净额显示为 0，退款率留空。
- 更长的滚动窗口按月汇总。交界月分成两段并标注实际起止日，避免同一根柱混入两期订单。含不完整月份时，系统不直接用总额给月份排名。
- [仿真生成器](../backend/warehouse/generator.py)把超过 7 天送达定义为延迟，延迟订单的退款最晚在下单后 7 天记入。其余订单可在送达后 4 天内退款。[归因分析](../backend/analysis/attribution.py)按规则上限保守预留 7 + 4 = 11 天。若本期所有订单都不足 11 天，界面会提示复核。当前生成器实际给未延迟订单抽取的配送时长为 1–5 天，所以[普通汇总](../backend/analysis/summary.py)按 5 + 4 = 9 天检查末期退款。两项设置都只适用于这套仿真数据。

[验证逐日对账、跨年、闰日和错误前提](../tests/test_rolling_attribution.py)

### 用同一批 SQL 核验两张衍生图

打开[华东归因案例](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=A01)，试着从图表追到原始 SQL。[计算模块](../backend/analysis/reconciliation.py)只接收已通过只读校验的结果行。[图表组件](../frontend/src/ask/Reconciliation.tsx)用 `sourceIndex` 指回原查询，因此即使图表菜单有七个选项，SQL 审计仍然只有五条。

- **净额拆解**来自「周期对比」的两行。先按分核对两期各自的 `实付 − 退款 = 净额`，再计算 `上期净额 + 实付增量 − 退款增量 = 本期净额`。主案例中间两根柱分别是 +107,651.23 元和 −183,601.50 元。金额缺失、超出分位精度或任一期未对账时，界面隐藏这张图。
- **同款对照**来自「批次与商品」。以本期退款分摊额最高的一行为起点，在相同 SKU、同一季度的其他批次中选择支付订单最多的一组。并列按批次编号排序。没有同季样本、分母为零、返回行达到上限或单数与比率不一致时，不展示对照。差值由图上两位小数的比率相减得到，单位为百分点。
- 本例的 376 / 466 和 5 / 57 是**含该商品且有退款的订单**占含该商品支付订单的比例。订单级退款表无法指出到底是哪一件商品被退。配送延迟与退款也可能发生在同一单。核对分母、计量单位和同组覆盖后，才适合提出进一步排查建议。

[用独立订单明细复算两份数仓](../tests/test_reconciliation.py) · [用浏览器检查金额、CSV 和 SQL 来源](../frontend/e2e/reconciliation.spec.ts)

## 8. 纠偏后，系统究竟记住了什么

[`Agent.feedback`](../backend/agent/engine.py) 根据 `run_id` 找到服务端保存的任务，`POST /api/feedback` 接受已完成的问题，也允许给陌生叫法补充口径。若审计码为 `scope_choice`，说明问题还存在多种统计范围，此时拒绝写入记忆。先选定范围再给结果点赞，记忆只对选定后的完整问法生效，另一种口径和原问题都不会套用它。点赞只能保存服务端已执行的 SQL。纠偏可提交修订 SQL 或确认团队叫法。多查询归因只允许改备注，以免主表和下钻采用不同口径。

反馈写入前会重新检查并试运行 SQL。空结果、无效列或敏感字段都无法通过。[`MemoryStore.save`](../backend/memory/store.py) 使用规范化问题作为唯一键。重复点赞不累积相同案例，后来的一次点赞也不能覆盖此前的纠偏。经验会跨服务重启保存，模型权重保持不变。

### 两种记忆分别做一次实验

**实验一，固定 SQL 只在同一范围内复用。** 在干净的本地环境提问「蓝标会员有多少？」会得到 `clarify`。假设业务方确认蓝标会员在本演示中特指华北非测试注册用户。向 `POST /api/feedback` 提交本次任务的 `run_id` 和 `kind="correction"`，将 `sql` 设为 `SELECT COUNT(*) AS members FROM users WHERE is_test=0 AND region='华北'`。再次提问应返回 **1,707**。关闭记忆后同一问题又需澄清。[接口测试](../tests/test_api.py) 中的 `test_correcting_an_unknown_term_runs_the_reviewed_sql_only_after_feedback` 复现了相同过程。

**实验二，团队叫法可以在新范围内重新计算。** 假设业务方确认「严选流水」指有效 GMV。在项目根目录运行下面的脚本。它通过 HTTPX 在进程内调用真实 API，临时数仓和经验库退出后自动清理，不会改变工作台记录。

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from backend.api.app import create_app
from backend.config import Settings
from backend.llm import LLMClient

async def experiment(directory):
    app = create_app(Settings(Path(directory)), LLMClient(mode="local"))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1"
    ) as client:
        async def ask(question, memory=True):
            body = {"question": question, "memory": memory}
            response = await client.post("/api/ask", json=body)
            return response.raise_for_status().json()

        first = "2025 Q2 华南严选流水是多少？"
        other = "请分渠道看2025 Q4华东的严选流水"
        cold = await ask(first)
        assert cold["status"] == "clarify"
        assert (await ask(other))["status"] == "clarify"

        response = await client.post("/api/feedback", json={
            "run_id": cold["id"], "kind": "correction",
            "term": "严选流水", "metric_id": "valid_gmv"
        })
        saved = response.raise_for_status().json()
        for question in (first, other):
            warm = await ask(question)
            print(warm["model"], warm["rows"], warm["sql"])
            assert any(m["id"] == saved["id"] and m["used"] for m in warm["memories"])

        assert (await ask(other, memory=False))["status"] == "clarify"
        deleted = await client.delete("/api/memories/" + saved["id"])
        deleted.raise_for_status()
        assert (await ask(other))["status"] == "clarify"

with TemporaryDirectory() as directory:
    asyncio.run(experiment(directory))
```

两次输出的模型标识应是 `reviewed-term`。华南第二季度为 **335,458.36 元**。华东第四季度按渠道拆为自然 136,235.43 元、广告 105,245.47 元、社交 87,084.15 元、推荐 64,210.52 元，加总恰好回到第 4 节的 **392,775.57 元**。第二条 SQL 应同时出现 `华东`、`2025-10-01`、`2025-12-31` 和 `GROUP BY u.channel`。这里传递的是 `valid_gmv` 这个定义，日期、地区与分组都由新问题决定。

### 为什么相似度高还不能直接用

[`MemoryStore.search`](../backend/memory/store.py) 对最近 500 条规范化问句做混合检索，另查精确问题和已确认叫法，默认返回 3 条。备注不参与排序。看到 `Run.memories` 有内容，只能说明找到了相似经验，要继续看 `used`。

- 对固定 SQL，[`conservative_match`](../backend/memory/store.py) 可以忽略「请问」等礼貌表达和部分书写差异，保留地区、数字、否定条件。改了时间或区域就不能直接沿用原 SQL。
- 对团队叫法，[`validate_term` 和 `expand`](../backend/memory/terms.py) 限制新名称和目标指标。[`_term_plan`](../backend/agent/engine.py) 只替换该名称，重新解析本次问题并编译。已有正式指标不能被随意覆盖，含有多个冲突口径时要求澄清。

可执行的纠偏仍可能在业务上定义错。上面的「蓝标会员」完全依赖人的定义。若要让团队共用经验，还应增加口径负责人、版本、审批记录和按组织隔离的存储。

## 9. 接入真实模型，如何判断它有没有参与

[`Settings.from_env`](../backend/config.py) 启动时读取根目录 `.env`，已有进程环境变量优先。参考 [`.env.example`](../.env.example) 配置，在修改后重启本机服务。模型配置只放在后端环境中，密钥不要进入仓库、截图或 `VITE_*` 变量。

| 配置 | 实际行为 |
|---|---|
| `DATAOPS_LLM_MODE=local` | 强制使用本地规划器，方便复现实验 |
| `DATAOPS_LLM_MODE=auto` | 默认无密钥时走本地，有密钥时选择兼容服务 |
| `DATAOPS_LLM_MODE=remote` | 启用兼容客户端，按提供方给定的 `DATAOPS_BASE_URL`、`DATAOPS_MODEL` 和 `DATAOPS_API_KEY` 请求模型 |

[`LLMClient`](../backend/llm/client.py) 使用 OpenAI 兼容的 `/chat/completions` 请求格式。可按所用服务的兼容接口配置 DeepSeek、Qwen、GLM 或 OpenAI。非本机地址要求 HTTPS 和密钥。已有本机 Ollama 兼容服务时，可显式设 `remote`、`http://127.0.0.1:11434/v1` 和本机已安装的模型名，回环地址允许空密钥。这里说明的是接口约定，各服务和模型的可用性需在目标环境实测。

**验证路径。** 先看 `GET /api/health` 中的 `mode` 和 `model`。再关闭记忆，提问「2025 年支付订单数是多少？」。检查本次 `Run.mode`、`Run.model`、状态和审查后的 SQL。不要用固定归因题验证外部调用，它会显示 `cohort-analysis`。服务配置错误、调用失败或输出格式异常时，请查看报错与[模型适配测试](../tests/test_llm.py)。

**数据边界。** 请求可能包含用户问题、选中的公开表结构、公式、易错点，以及最多一条符合条件的已审 SQL 示例。修复时还可能包含前次 SQL 和精简诊断。系统不会主动附上查询结果行、表样本或反馈备注。问题文本和示例本身仍可能携带业务信息，使用真实服务前应确认数据发送范围。后端向浏览器推送的 SSE 是任务阶段事件，适配器调用模型时使用 `stream=False`。

## 10. 从哪个测试开始排查

下面的命令可在仓库根目录分开运行。Windows 使用启动脚本创建的虚拟环境，其他系统把解释器路径换成 `.venv/bin/python`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_api.py tests/test_engine.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_attribution.py tests/test_analysis.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_guardrails.py tests/test_healing.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_contract_policy.py tests/test_contract_probes.py tests/test_contract_runtime.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_progressive_red.py tests/test_v3_transport.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_v3_holdout.py tests/test_v3_mutations.py tests/test_v3_publication.py
.\.venv\Scripts\python.exe -m backend.eval.v3.replay --check
.\.venv\Scripts\python.exe -m scripts.profile_probes --check
.\.venv\Scripts\python.exe -m scripts.export_v3 --check
.\.venv\Scripts\python.exe -m pytest -q tests/test_catalog.py tests/test_planner.py tests/test_memory.py
.\.venv\Scripts\python.exe -m backend.eval.run_dataops_eval --check
```

| 现象 | 从哪里找证据 |
|---|---|
| 页面有结果，API 却没收到请求 | [客户端](../frontend/src/client.ts) 是否选择了 `demo`，本机地址中是否包含 `live=1` |
| 主表正确，商品退款额却对不上 | [归因测试](../tests/test_attribution.py) 与 [`_reconciled`](../backend/eval/scoring.py) 是否分别按分核对了渠道、原因和批次 |
| 后端显示已确认，重复点击失败 | [并发确认测试](../tests/test_api.py) 验证同一计划只能消费一次 |
| 想确认执行器能独立拒绝访问 | [`test_sqlite_independently_enforces_policy`](../tests/test_guardrails.py) 在测试中单独验证数据库授权层 |
| 语法和执行错误轮流出现 | [`test_syntax_and_sqlite_retries_share_one_three_attempt_budget`](../tests/test_healing.py) 检查是否共享三次改写额度 |
| 纠偏后换地区却得到旧答案 | 检查 [`_context`](../backend/agent/engine.py)、`memories[].used`、`model` 和最终 SQL 中的过滤条件 |

最后一条命令在临时目录重新运行[离线评测](../backend/eval/run_dataops_eval.py)，核对已提交的结果和报告，不改写它们。读[评测与红队报告](EVAL_AND_REDTEAM_REPORT.md)时，先看题集、比较组和分母，再看准确率。[评分器](../backend/eval/scoring.py) 将实际查询结果与独立参考 SQL 的结果逐项比较。故障注入、红队拦截与业务答题分开看。`prompt_tokens` 和 `full_tokens` 来自[本地估算](../backend/agent/grounding.py)，不能代替服务商计费记录。

### 用 60 个日常问题检查修复是否有效

先运行第一条命令，复核第 37 题「仅含 AX-17」的首轮答复、本轮答复和独立参考。再运行第二条命令，核对整份[经营问数回归记录](BUSINESS_REGRESSION.md)。两条命令都不会改写报告。

```powershell
.\.venv\Scripts\python.exe -m backend.eval.field_regression --case 37
.\.venv\Scripts\python.exe -m backend.eval.field_regression --check
```

[执行脚本](../backend/eval/field_regression.py)先校验题集和首轮记录的文件摘要，再用种子 42 创建临时数仓，关闭记忆并在本地运行。[独立参考实现](../backend/eval/field_reference.py)读取事实表，用 Python 重算客群、日期和金额。例如第 37 题直接检查每笔订单的商品编码集合是否只有 `AX-17`，可交叉核对规划器的 `NOT EXISTS`。开发者已经根据这批问题调整过规则，澄清单列，结果只用于检查回归，不计入 50 题主评测或检索保留集。

这套工程展示了在合成数据上如何解释和复查一次分析。面试时最有说服力的演示，是现场把华东改成华南、把环比改成同比，打开 SQL 说明哪些筛选应变化、哪些指标定义应保持。接入真实企业数据前，还需要落实身份认证、租户和行级权限、敏感聚合保护及独立的审批与审计存储。
