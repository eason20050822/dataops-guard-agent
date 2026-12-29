# 面试演示｜实付涨了，为什么净 GMV 还在跌？

**面试前**，先把[单文件版](https://eason20050822.github.io/dataops-guard-agent/standalone/DataOps-GuardAgent.zip)解压到桌面。联网时按顺序开好三个标签页。[智能问数](https://eason20050822.github.io/dataops-guard-agent/#/ask) · [安全演练 R04](https://eason20050822.github.io/dataops-guard-agent/#/security?case=R04) · [评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval)。前三分钟演示回放，想换条件时再切本机引擎。

## 三分钟公开演示

| 时间 | 屏幕操作 | 可以直接说 |
|---|---|---|
| 0:00–0:20 | 保留默认「净 GMV 归因」，指向前两张指标卡。 | “这里回放的是本机对 8 张表、75,306 行合成数据的分析。2025 年第四季度，华东实付环比涨了 22.44%，净 GMV 却跌了 16.58%。为什么？” |
| 0:20–0:50 | 点「业务口径」查看净 GMV，再点「净额拆解」，指向瀑布图中间两根柱。 | “生成 SQL 前，系统先查指标定义。这里按下单日归集，剔除测试账号，用已支付金额减掉已结算退款。两季一对比，退款增量比实付增量多了 75,950.27 元，正好等于净 GMV 减少的金额。” |
| 0:50–1:20 | 点「查看分析与行动建议 → 查看对照图」，比较 AX-17 的 E25Q4 和 N25Q4 两批。 | “这个批次分摊了当季退款额的 89.18%。它的履约延迟率是 92.92%，同款另一批只有 1.75%。两组分别是 466 单和 57 单。我会先查发货和签收记录，单靠这个对比还不能认定原因。” |
| 1:20–1:40 | 点「SQL 审计」，确认已选中「批次与商品」，在原文中找到 `ROW_NUMBER()`。 | “一张订单可能有多件商品。直接关联会重复算退款。我按商品行金额占比分摊，先取整到分，再按余数从大到小补齐尾差。” |
| 1:40–2:10 | 切到 R04，点「回放此项」。再点列表中的 R06「堆叠语句」，最后点「回放全部 15 项」。 | “R04 触碰受保护的隐私列，R06 含多条语句。看执行路径，两题都没进入执行阶段。这 15 个预设样本全部在预期层拦截，覆盖范围限于这套题。” |
| 2:10–2:40 | 切到「评测看板」，在「记忆实验」点「回放纠偏实验」→「下一轮」→「对照两次 SQL」。 | “人工把‘严选流水’绑定到有效 GMV。原题查华南二季度，回访改成华东四季度，还要求按渠道分组。看两条 SQL，系统沿用指标定义，重新生成筛选和分组。” |
| 2:40–3:00 | 在弹窗顶部点「5 条」，指向「两份快照均答对」和「全部业务题」。 | “每确认一个叫法，就在两份数据上重测。五道回访题从零道通过到全部通过，业务题从 30/35 到 35/35。系统记住了术语，模型权重没有更新。” |

**复核时用精确到分的金额**，即 `107,651.23 − 183,601.50 = −75,950.27 元`。按原因分，「履约延迟」占退款额 90.76%。按商品批次分，E25Q4 占 89.18%。同一笔退款可能同时计入两组，不能相加。

## 单文件断网演示

1. 把 `DataOps-GuardAgent.html` 单独放到一个新文件夹，关闭网络后用 Chrome 或 Edge 双击打开。右上角显示「离线回放」即可开始。打开方式是 `file://`，无需 Python、Node.js 或本机服务。
2. 保留默认华东归因，依次点「净额拆解」「SQL 审计」。侧栏进入「安全演练」，点「回放全部 15 项」。接着到「口径与记忆」搜索「有效流水」，最后在「评测看板」回放纠偏实验。手机上点左上角打开导航。
3. 要在断网时选择特定题目，回到「智能问数」，点「示例问题」并输入题号。浏览器内的纠偏是本地备注，禁用站点存储时只在当前页面生效。要演示保存新术语和重新编译 SQL，请用下方本机实验。

<details>
<summary>从源码构建并自动断网验收</summary>

在仓库根目录运行以下命令。首次安装依赖和 Chromium 需要联网，演示时只需带走 `frontend/standalone/DataOps-GuardAgent.html`。

```bash
npm --prefix frontend ci
npm --prefix frontend run build:offline
cd frontend
npx playwright install --only-shell chromium
npm run test:offline
```

[打包脚本](../frontend/scripts/build-offline.mjs)把同一套 React 组件、样式、字体和三份公开 JSON 写入 HTML。构建不会读取本机数仓或个人记忆。[断网测试](../frontend/offline/standalone.spec.ts)把 HTML 单独复制并改名，在禁用网络的 Chromium 中检查数据一致性、页面交互、浏览器存储以及 CSV 和 JSON 导出。[发布流程](../.github/workflows/deploy-pages.yml)只在验收通过后发布文件，并提供一个仅含该 HTML 的 ZIP 方便下载。

</details>

## 可选加演 30 秒｜让面试官决定订单范围

打开 [C02 非全额退款订单的实付额](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=C02)，先指给面试官看「SQL 审计」旁边的 0。请对方选择是否包含从未退款的订单。保留未退款单时为 **102,458.33 元**，只计部分退款单时为 **2,008.45 元**。刷新原链接即可试另一种口径。两者都取退款前的订单实付额，退款状态只观察到 2025-12-31。

若切到本机，在「运行设置」开启「执行前人工确认」，输入 `2025 年 12 月华北非全额退款订单的实付额`。选择「只计部分退款订单」，在「SQL 审计」核对 `r.amount > 0` 和 `r.amount < o.paid_amount`。这时还看不到金额，点「确认执行」后才显示。演示结束后关闭人工确认。

## 加演 90 秒｜现场让系统学会一个叫法

提前在仓库根目录新开 PowerShell，执行下方三行。首次安装依赖需要联网。每次完整执行都会在 `.local/` 下新建独立数据目录，保留原有记忆库。等到页面显示「本机 · 离线引擎」再开始计时。

```powershell
$env:DATAOPS_LLM_MODE = 'local'
$env:DATAOPS_DATA_DIR = '.local\demo-' + [guid]::NewGuid().ToString('N')
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start_local.ps1
```

1. **0–15 秒**　在[本机工作台](http://127.0.0.1:5173/?live=1&port=8000#/ask)按 `Ctrl+K`，粘贴 `2025 Q2 华南严选流水是多少？`，回车。出现「需要补充口径」。先让面试官看到系统对陌生叫法会请求澄清。
2. **15–35 秒**　点「纠偏」→「绑定团队叫法」。在「团队叫法」填 `严选流水`，在「标准指标」选「有效 GMV」，点「保存绑定」。等「团队叫法已绑定」出现。
3. **35–55 秒**　按 `Ctrl+K` 换成 `请分渠道看2025 Q4华东的严选流水`，回车。点「表格视图」，核对自然渠道 **136,235.43 元**，四个渠道合计 **392,775.57 元**。
4. **55–75 秒**　点「召回记忆」，指出「按口径重编译」。点「SQL 审计」→「查看原文」，核对 `华东`、`2025-10-01` 和 `GROUP BY u.channel`。有效 GMV 剔除全额退款单，部分退款单保留原实付，所以金额高于先前的净 GMV。
5. **75–90 秒**　点「运行设置」关闭「召回长期记忆」，点「完成」。保留回访问题，点「运行分析」，再次出现「需要补充口径」。这一步检验了刚才的答案是否依赖记忆。

演示后按 `Ctrl+C` 停止服务，关闭这个 PowerShell 窗口。要复演冷启动，重新运行全部三行即可。

## 现场卡住时

| 现象 | 最快恢复方法 |
|---|---|
| 公网页面提示「尚未收录」，或看不到「绑定团队叫法」 | 点「净 GMV 归因」恢复演示。要改提问或写入服务器记忆，切到本机工作台。公网纠偏仅存浏览器备注。 |
| 打开 R04 就有结论，进度仍为 0/15 | 这是记录预览。点「回放此项」后才计入本轮，规则代码应为 `private_column`。 |
| 启动提示端口被占用 | 在启动命令末尾加 `-ApiPort 8067 -WebPort 5167`，使用脚本新打开的地址。 |
| 现场断网或本机来不及启动 | 双击已解压的 `DataOps-GuardAgent.html`，确认右上角显示「离线回放」。若已装好本机依赖，可在启动命令末尾加 `-SkipInstall` 运行真实查询。 |

**追问时打开源码**　[批次分摊与尾差](../backend/agent/attribution.py) · [SQL 只读检查](../backend/guardrails/sql.py) · [两份数仓的纠偏实验](../backend/eval/memory_trial.py) · [本机操作的浏览器测试](../frontend/e2e/terminology.spec.ts) · [25 道面试追问](INTERVIEW_PLAYBOOK.md)

## 22 个延伸问题

以下案例用于切换业务条件，均不计入 50 题基准。每次只挑一组，用表格视图核对数字，再到 SQL 审计找对应的筛选条件。

<details>
<summary>按追问方向选题，离线可直接搜索 X01 至 X22</summary>

| 追问 | 打开记录 | 演示时看哪里 |
|---|---|---|
| 同比变化怎么读？ | [X01 月度净额](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X01) · [X02 季度退款率](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X02) | 金额看相对变化率，两个退款率相减用百分点。 |
| 同款的两个批次差多大？ | [X03 E25Q4](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X03) · [X04 N25Q4](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X04) | 订单退款率分别为 80.69% 和 8.77%。回到 A01 看两组样本量。 |
| 为什么退款图的数字不同？ | [X05 季度延迟退款额](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X05) · [X10 月度原因分布](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X10) | 前者查第四季度金额，后者查 12 月各原因的单数。先核对单位和日期范围。 |
| 日期到底归谁？ | [X06 次月留存](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X06) · [X07 工单创建日](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X07) | 最后一季缺 12 月新客的完整次月数据。工单则按创建日统计，10 月共 126 单。 |
| 能直接接受“下滑”的前提吗？ | [X08 滚动 90 天](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X08) · [X09 最近 7 天](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X09) | 90 天窗口从 10 月 3 日起。最近两周净额从 24,952.20 元增至 39,573.10 元，先纠正问题里的方向。 |
| 基期可以自选吗？ | [X11 Q4 与 Q2](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X11) · [X12 上月同期](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X12) | 季度比较跳过 Q3。11 月 15–30 日对照 10 月 15–30 日，都取 16 天。 |
| 增量应该按谁汇总？ | [X13 支付订单](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X13) · [X14 复购贡献](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X14) | 从 348 单到 425 单净增 77 单。复购贡献先筛出复购买家，再统计他们当年的净额。 |
| “含”和“仅含”有什么区别？ | [X15 含 AX-17](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X15) · [X16 仅含 AX-17](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X16) | 523 单中有 494 单只买了这款商品。打开 SQL 看另外 29 单如何被排除。 |
| 条件作用于哪个对象？ | [X17 单笔退款门槛](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X17) · [X18 月内新客](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X18) | 一题逐笔判断退款是否超过 300 元，一题同时限定注册时间和下单时间。 |
| 两条线能直接相减吗？ | [X19 区域退款率](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X19) · [X22 渠道净额](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X22) | 两地退款率之差从 31.37 缩至 24.79 个百分点。两个渠道的 Q4 净额相差 77,418.20 元。 |
| 怎样同时核对同比和环比？ | [X20 单月净额](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X20) · [X21 季度退款率](https://eason20050822.github.io/dataops-guard-agent/#/ask?case=X21) | 单月净额同比下降 8.65%、环比下降 4.62%。换到季度退款率，检查同比、环比各自的基期。 |

</details>
