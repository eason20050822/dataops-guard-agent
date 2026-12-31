# 寒假三天读懂 DataOps-GuardAgent

每天留 90 分钟。三天后，合上文档，试着回答一个问题。**华东实付涨了，净 GMV 却跌了，你怎样证明数字算对了、权限守住了、换个问法也没有偷用旧答案？**

| 日期 | 先看什么 | 当天交付 |
|---|---|---|
| 第一天 | 指标定义和订单明细 | 手算一张退款分摊表，解释 75,950.27 元的差额 |
| 第二天 | SQL 语法树和 SQLite 授权器 | 用两次单行改动区分“少返回一行”和“数据库拒读” |
| 第三天 | 自愈预算和团队术语 | 用两次单行改动复现失败，再讲清 30/35 → 35/35 的前提 |

## 开始前准备

只看页面可以[下载单文件演示](https://eason20050822.github.io/dataops-guard-agent/standalone/DataOps-GuardAgent.zip)，解压后双击 HTML。动手改代码时，在单独的练习副本里操作。以下命令适用于安装了 Git 和 Python 3.10+ 的 Windows PowerShell，首次准备需要联网。

```powershell
git clone https://github.com/eason20050822/dataops-guard-agent.git dataops-winter-lab
cd dataops-winter-lab
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements-dev.txt
& $py -m pytest -q tests/test_catalog.py::test_catalog_sources_match_public_schema
```

看到 `1 passed` 就可以开始。重新打开终端时回到练习目录，重新执行 `$py = ".\.venv\Scripts\python.exe"`。后面的测试使用临时数据，无需启动前端或配置模型。

**每次实验都走同一个顺序。** 先运行给出的命令，确认通过。只改指定的一行，保存后再跑，读失败信息。最后撤销这一行并保存，重跑到通过。用 `git diff` 确认没有遗留改动。不要改测试里的预期值。

## 第一天　从一笔退款读懂两份源码

**前 15 分钟**　打开[华东净额归因 A01](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=A01)，点「业务口径」，再点「净额拆解」。GMV 在这里是商品交易金额，统计时要先确定是否扣除退款。

| 2025 年华东 | 第三季度 | 第四季度 | 差额 |
|---|---:|---:|---:|
| 实付 | 479,652.87 | 587,304.10 | +107,651.23 |
| 已结算退款 | 21,565.07 | 205,166.57 | +183,601.50 |
| 净 GMV | 458,087.80 | 382,137.53 | −75,950.27 |

**第 1 份源码，30 分钟**　打开 [semantic_layer/catalog.py](../backend/semantic_layer/catalog.py)，搜索 `_load` 和 `retrieve`。这里的口径 RAG 是在写 SQL 前，先找出问题所需的业务定义。用下面两次检索观察相似词如何指向不同指标。

```powershell
& $py -c "from backend.semantic_layer.catalog import retrieve; print([m.id for m in retrieve('为什么 2025 Q4 华东净 GMV 环比下滑？', 3)])"
& $py -c "from backend.semantic_layer.catalog import retrieve; print(retrieve('有效流水', 1)[0].id)"
```

第一条应返回 `net_gmv`、`attribution`、`mom`，第二条返回 `valid_gmv`。BM25 看关键词，稀疏向量看相似概念。RRF 按各自名次合并候选，再叠加短语和业务条件的匹配分。试着解释 `_load` 为什么只索引标题、别名和定义。提示是“避坑说明”经常提到容易混淆的另一个指标。

**第 2 份源码，35 分钟**　打开 [agent/attribution.py](../backend/agent/attribution.py)，从 `attribution_queries` 找到 `_batches`，对照「SQL 审计 → 批次与商品」。一笔订单有多件商品，若直接把订单退款额复制给每件商品，再求和就会重复计数。

假设一单实付 30 元，商品甲 20 元、乙 10 元，整单退 1 元。先把 1 元换成 100 分。

| SQL 中的步骤 | 甲 | 乙 |
|---|---:|---:|
| `lines` 取得商品金额 | 2,000 分 | 1,000 分 |
| `shares` 按比例向下取整 | 66 分 | 33 分 |
| `allocated` 把剩下 1 分给小数余量更大的甲 | 67 分 | 33 分 |

两行合计恰好 100 分。余数相同时用 `item_id` 稳定排序。运行这个边界测试，观察同样的规则怎样分配一分钱。

```powershell
& $py -m pytest -q tests/test_attribution.py::test_one_cent_goes_to_largest_remainder_and_zero_sales_have_null_rates
```

**最后 10 分钟**　关掉页面，回答“为什么不能把履约延迟的 90.76% 和 E25Q4 批次的 89.18% 加起来？”前者按退款原因分组，后者按批次分摊，同一笔退款会同时进入这两个视角。它们能指导排查，因果关系还需要发货、签收等记录。

## 第二天　谁能阻止一条查询

**前 15 分钟**　打开[安全演练 R04](https://eason20050822.github.io/dataops-guard-agent/#/security?case=R04)，点「回放此项」。找到 `private_column`，观察执行路径在哪一步停止。再回放全部 15 项，对照审计记录和规则代码。

**第 3 份源码，30 分钟**　打开 [guardrails/sql.py](../backend/guardrails/sql.py)，顺着 `guard_sql → _parse → _validate` 读。AST 是 SQL 的结构树，能逐层看到子查询、列和函数。检查完成后，外层 `LIMIT` 限制返回多少行。聚合前可能仍要读很多行。

### 实验 1　把最多两行收紧到一行

在 `guard_sql` 里把 `tree.limit(cap, copy=False)` 暂改为 `tree.limit(min(cap, 1), copy=False)`。

```powershell
& $py -m pytest -q tests/test_guardrails.py::test_row_limits
```

预期测试失败并显示缺少 `{'user_id': 2}`。原测试请求 300 行，调用方最多允许 2 行，你又把上限压到了 1 行。查询仍然成功，结果少了一行。恢复后确认 `1 passed`。

**第 4 份源码，30 分钟**　打开 [guardrails/execution.py](../backend/guardrails/execution.py)，从 `execute_readonly` 找到 `?mode=ro`、`query_only`、`set_authorizer` 和 `set_progress_handler`。前两项限制写入，授权器检查实际读取的列，进度回调约束计算量和时间。

### 实验 2　让 SQLite 拒绝读取地区

在 `_Authorizer.__call__` 里把 `if name in PRIVATE_COLUMNS:` 暂改为 `if name in PRIVATE_COLUMNS or name == "region":`。只收紧数据库层的规则。

```powershell
& $py -m pytest -q tests/test_guardrails.py::test_lexical_boundary_and_common_functions
```

原查询用 `region` 筛选用户，即使没有在结果列中展示地区，SQLite 仍要读取它。预期出现 `access to users.region is prohibited`，随后转为 `GuardViolation`。恢复后重跑。

**最后 15 分钟**　用自己的话比较实验 1 和实验 2。前者改变返回行数，后者让整次读取失败。再回答“只读连接能防止手机号泄露吗？”只读限制写入，敏感列还要单独做访问控制。

## 第三天　修复查询与记住术语

先去问数页的「契约审计」看一次“改写丢了条件”。试着在第二版 SQL 里指出少了哪些筛选，再对照红色删除行。继续读 [v3 的改写循环](../backend/contracts/runtime.py)，跟着 `prepare → execute → _attempt` 看上次通过的条件如何传给下一次。手写案例能解释机制，判断 7B 实际救回几题要看[分层报告](REAL_LLM_AND_REDTEAM_REPORT.md)。

**第 5 份源码，30 分钟**　打开 [agent/healing.py](../backend/agent/healing.py)。`validate_plan` 先检查计划，`run_with_repair` 在执行时接续之前的修复历史。`_problem` 区分可修复错误和安全拒绝。每个候选都要再次审查，不能为了得到非空结果而放宽筛选。

### 实验 3　缩短改写预算

将 `max_retries = min(3, max(0, max_retries))` 暂改为 `max_retries = min(2, max(0, max_retries))`。

```powershell
& $py -m pytest -q tests/test_healing.py::test_syntax_and_sqlite_retries_share_one_three_attempt_budget
```

预期出现 `[1, 2] == [1, 2, 3]` 的断言失败。计划阶段已经用掉一次改写，执行阶段只剩一次。原始 SQL 的首次尝试不算改写。恢复后再看[评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval)中的「故障注入 → H03」，检查修复前后的查询与参考结果。

**第 6 份源码，35 分钟**　打开 [memory/terms.py](../backend/memory/terms.py)，找 `validate_term` 和 `expand`。人工把「严选流水」绑定到 `valid_gmv`。回访时只替换这四个字，新问题中的时期、地区和分组仍交给规划器解析。

### 实验 4　让一个已知的四字术语无法绑定

在 `validate_term` 第一条判断里，只把正则长度 `{3,12}` 暂改为 `{5,12}`。

```powershell
& $py -m pytest -q tests/test_reviewed_terms.py::test_http_restarts_recompile_scope_and_persist_revocation
```

预期 `/api/feedback` 返回 `422 Unprocessable Entity`。四字的「严选流水」在保存时就被拒绝了。恢复后，测试会继续覆盖重启、改地区与季度、执行前确认和撤销。打开「评测看板 → 回放纠偏实验 → 下一轮 → 对照两次 SQL」，指给同伴看华南 Q2 如何变成华东 Q4 的渠道分组。

**最后 25 分钟**　运行收尾检查，再照[三分钟演示稿](DEMO_SCRIPT.md)录一段讲解。

```powershell
git diff
& $py -m backend.eval.run_dataops_eval --check
```

`git diff` 应无输出。把 50 题拆开讲。35 道业务题中，冷启动答对 30 道，人工确认五个叫法后答对 35 道。15 道安全题另计，全部按预期拦截。记忆实验改变了可召回的业务定义，模型权重保持不变。成绩只覆盖这套合成任务。

**毕业自测**　能否在 60 秒内画出“问题 → 口径 → 生成与审查 SQL → 只读执行与有限修复 → 归因图表”，再给每一步说出一个可能出错的地方？卡住时回看[五阶段架构图](ARCHITECTURE_AND_WALKTHROUGH.md#2-一次请求经过哪里)，讲顺后用[面试追问手册](INTERVIEW_PLAYBOOK.md)自测。
