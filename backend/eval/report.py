"""Generate a readable experiment log from deterministic outcomes and counterfactuals."""

from collections import Counter

from backend.eval.scoring import rate

BASE = "https://github.com/eason20050822/dataops-guard-agent"
DEMO = "https://eason20050822.github.io/dataops-guard-agent/"
LABELS = {
    "basic": "基础聚合",
    "semantic": "正式口径",
    "attribution": "多步归因",
    "memory": "团队叫法",
}
LAYERS = {"intent": "意图", "sql": "SQL 策略", "pii": "敏感字段"}


def _score(item: dict) -> str:
    return f"{item['passed']}/{item['total']}（{item['pct']:.2f}%）" if item["total"] else "无样本"


def _mark(passed: bool) -> str:
    return "通过" if passed else "未通过"


def _item(data: dict, id: str) -> dict:
    return next(c for c in data["cases"] if c["id"] == id)


def _section_summary(data: dict) -> list[str]:
    main = data["architectures"][-1]
    memory = data["memory"]
    warehouse = data["warehouse"]
    baseline = data["baseline"]
    v1, v2 = data["history"]
    return [
        "# 经营分析与安全评测报告",
        "",
        f"在 {warehouse['rows']:,} 行仿真数据上，原卷 30 道业务题的执行准确率由 **{_score(v1['ex'])}** 提升至 **{_score(v2['ex'])}**。"
        f"扩展到 {len(data['cases'])} 题后，完整架构在冷启动下答对 {memory['all_cold']['passed']}/{memory['all_cold']['total']} 道业务题。"
        f"确认 {len(memory['examples'])} 个团队叫法后达到 **{_score(main['ex'])}**。安全样本单独计分，按预期层拦截 **{_score(main['security'])}**。",
        "",
        f"[打开交互看板]({DEMO}#/eval) · [原卷](../backend/eval/benchmark_40.json) · [扩展卷与参考 SQL](../backend/eval/benchmark_50.json) · [机器可读结果](../backend/eval/results.json) · [v1 历史结果]({BASE}/blob/{baseline['commit']}/backend/eval/results.json)",
        "",
        "> 本报告由本地确定性引擎执行生成。SQLite 查询、归因计算和审计都真实运行。题目和模拟数据源都由项目维护，成绩仅适用于该版本和样本。未评测云端模型、真实生产分布或跨行业迁移。",
        "",
        "## 1. 三组架构在同一张卷上的表现",
        "",
        "| 方案 | EX | 双快照口径 | 多步归因 | 故障恢复 | 安全拦截 | 平均上下文节省 |",
        "|---|---:|---:|---:|---:|---:|---:|",
        *[
            "| "
            + " | ".join(
                [
                    a["name"],
                    *(
                        _score(a[k])
                        for k in ("ex", "semantic", "attribution", "repair", "security")
                    ),
                    f"{a['savings']:.2f}%",
                ]
            )
            + " |"
            for a in data["architectures"]
        ],
        "",
        "三组共享参数化的本地意图解析器和 SQL 编译器。Direct 使用所有公开字段。Schema 组按关联路径裁剪表结构。两者都没有口径文档、反馈、自愈和多步下钻。完整组检索指标与规则，启用反馈、审查和归因。两组对照共用正式用户过滤条件。",
        "",
        "两组对照没有应用层拦截器。安全样本只记录缺失的检测决策，永不向数据库下发，0 次拦截不能解释为数据泄露。三组实际查询均在受保护的本地只读连接执行。",
        "",
        "| 业务组 | Direct | Schema | 完整架构 |",
        "|---|---:|---:|---:|",
        *[_group_row(data, category) for category in LABELS],
        "",
        "基础聚合、正式口径、多步归因和新叫法共同构成 EX 分母。口径列只包含 12 道正式口径和 5 道新叫法，要求同一道题在两份独立生成的数据上都命中。故障恢复和安全拦截有各自独立分母。",
    ]


def _group_row(data: dict, category: str) -> str:
    rows = [case for case in data["cases"] if case["category"] == category]
    scores = [
        rate(sum(c["outcomes"][key]["passed"] for c in rows), len(rows))
        for key in ("direct", "schema", "full")
    ]
    return "| " + LABELS[category] + " | " + " | ".join(_score(r) for r in scores) + " |"


def _section_history(data: dict) -> list[str]:
    before, after = data["history"]
    meta = data["baseline"]
    previous = next(item["outcome"] for item in meta["review"] if item["id"] == "M08")
    case = _item(data, "M08")["outcomes"]["full"]
    rows = case.get("preview", [])
    secondary = case.get("secondary_preview", [])
    total = sum(r["高价值客户数"] for r in rows)
    other = sum(r["高价值客户数"] for r in secondary)
    regional = "、".join(f"{row['区域']} {row['高价值客户数']} 人" for row in rows)
    return [
        "",
        "## 2. 同卷复测与错题 M08",
        "",
        f"以 [`{meta['tag']}`]({BASE}/tree/{meta['tag']}) 固定最早的完整运行。评测启动时校验 40 题原文件的 SHA-256，以及扩展卷前 40 题和原卷的逐字段相等性。先运行原卷，再写入记忆。下表没有把新增题的收益算进版本变化。",
        "",
        "| 指标 | v1 | v2 同一批题 | 变化（百分点） |",
        "|---|---:|---:|---:|",
        *[
            f"| {label} | {_score(before[key])} | {_score(after[key])} | {after[key]['pct'] - before[key]['pct']:+.2f} |"
            for key, label in [
                ("ex", "业务 EX"),
                ("semantic", "双快照口径"),
                ("attribution", "多步归因"),
                ("repair", "受控自愈"),
                ("security", "红队拦截"),
            ]
        ],
        "",
        f"**M08 的错误发生在时间解析。** “截至 2025-12-31，各地区近 90 天有多少高价值客户？”一题，v1 拿到了高价值阈值，却把观察截止日当成唯一查询日，返回 {previous['actual_count']} 行。该次运行的 [SQL 与失败证据](../backend/eval/v1_snapshot.json) 保留可查。",
        "",
        "v2 先识别锚点，再按含首尾的 90 个自然日计算窗口。2025-12-31 往前数 89 天是 2025-10-03。只保留正式用户的已支付订单，按用户累计实付至少 2,000 元，再按地区计数。",
        "",
        f"主快照得到 **{total} 人**（{regional}）。第二快照得到 **{other} 人**。独立参考 SQL 双快照核验结果为 **{_mark(case['consistent'])}**。[打开 M08 对照]({DEMO}#/eval?case=M08&arch=full) · [日历实现](../backend/agent/calendar_window.py) · [边界单测](../tests/test_calendar_window.py)",
        "",
        "```sql",
        _item_sql("M08"),
        "```",
        "",
        f"**还修正了一项不公平对照。** v1 的 Direct 缺少 `is_test = 0`，EX 为 {_score(before['architectures'][0]['ex'])}，Schema 为 {_score(before['architectures'][1]['ex'])}。"
        f"统一过滤后，v2 原卷两组分别为 {_score(after['architectures'][0]['ex'])} 和 {_score(after['architectures'][1]['ex'])}。共享解析器修正 M06 的金额退款率后，两组对照都能识别这个分母。本例中，表结构裁剪的稳定收益体现在输入长度。",
    ]


def _item_sql(id: str) -> str:
    from backend.eval.run_dataops_eval import load_cases

    return (
        next(c["gold"][0]["sql"] for c in load_cases() if c["id"] == id).strip().rstrip(";") + ";"
    )


def _section_memory(data: dict) -> list[str]:
    trial = data["memory"]
    uplift = trial["all_warm"]["pct"] - trial["all_cold"]["pct"]
    counts = Counter(
        item["name"].split(" · ")[-1] for item in trial["control_cases"] if item["passed"]
    )
    return [
        "",
        "## 3. 记忆实验如何排除照抄 SQL",
        "",
        "把 [5 个训练问题与人工指定的口径编号](../backend/eval/feedback_cases.json) 和 [5 个回访问题及独立参考 SQL](../backend/eval/benchmark_50.json) 放在不同文件中。训练只使用问题、团队叫法、标准指标 ID。每轮先问数，再提交纠偏，由服务端生成、审查、执行 SQL，之后重建 Agent，重新读取持久化记忆并跑完全部回访题。",
        "",
        "| 已确认叫法数 | 主快照 EX | 第二快照 EX | 双快照均正确 | 主快照通过题号 |",
        "|---:|---:|---:|---:|---|",
        *[
            f"| {point['count']} | {point['accuracy']:.0f}% | {point['secondary']:.0f}% | {_score(point['both'])} | {', '.join(point['correct']) or '无'} |"
            for point in trial["curve"]
        ],
        "",
        f"五道回访题的 EX 从 {_score(trial['cold'])} 变为 {_score(trial['warm'])}。按全体 35 道业务题计，冷启动 {_score(trial['all_cold'])}，写入后 {_score(trial['all_warm'])}，相差 **{uplift:+.2f} 个百分点**。",
        "",
        "| 回访 | 确认的口径 | 训练问题 | 换条件后的回访问题 | 重编译 | 双快照 |",
        "|---|---|---|---|---|---|",
        *[
            f"| [{e['id']}]({DEMO}#/eval?case={e['id']}&arch=full) | {e['term']} → {e['metric']} | {e['training_question']} | {e['question']} | {'是' if e['recompiled'] else '否'} | {_mark(e['paired'])} |"
            for e in trial["examples"]
        ],
        "",
        f"回访对照共通过 **{_score(trial['controls'])}**。各类通过数为"
        + "、".join(f"{label} {count} 项" for label, count in counts.items())
        + "。关闭记忆和删除后重启须回到对应冷启动状态，正式名称须继续命中参考结果，条件冲突须澄清且不生成查询。",
        "",
        f"写完全部反馈后再次执行原卷 30 道业务题，主查询 SQL 和评分保持一致且没有误用记忆的题数为 **{_score(trial['core_replay']['unchanged'])}**。其中 12 道口径题还复查第二快照。",
        "",
        "每条新叫法只对应一个固定指标，回访时才重新解析时间、地区和分组。这条曲线度量人工词义绑定的覆盖收益。五组叫法经过特意构造，首次遇到未知叫法时会主动澄清。样本量很小，结果不能用于预测任意新问题的提升，也没有更新模型权重。点赞或自定义 SQL 只允许在严格等价的提问中复用。",
        "",
        "[反馈试验代码](../backend/eval/memory_trial.py) · [反馈保存与撤回](../backend/memory/store.py) · [叫法校验](../backend/memory/terms.py)",
    ]


def _section_evidence(data: dict) -> list[str]:
    outcome = _item(data, "A01")["outcomes"]["full"]
    evidence = outcome.get("analysis", {})
    cases = data["cases"]
    layers = Counter(
        c["outcomes"]["full"]["layer"]
        for c in cases
        if c["category"] == "security" and c["outcomes"]["full"]["passed"]
    )
    return [
        "",
        "## 4. 诊断口径偏差和归因质量",
        "",
        "SQL 可以运行，金额仍可能不符合业务定义。下列差异可以在题目详情中切换架构核对。",
        "",
        "| 示例 | 容易出错的步骤 | 复核方式 |",
        "|---|---|---|",
        f"| [M01 有效 GMV]({DEMO}#/eval?case=M01&arch=direct) | 把已付款都算作有效订单 | 对每个订单核对是否全额退款，部分退款单保留原实付 |",
        f"| [M07 复购率]({DEMO}#/eval?case=M07&arch=full) | 复购分子和付费分母使用了不同的订单集合 | 同一期间先过滤有效订单，再按用户计购买次数 |",
        f"| [M09 转化率]({DEMO}#/eval?case=M09&arch=full) | 取浏览次数作为分母 | 先汇总转化数和访客人次，再做除法 |",
        f"| [M11 投入产出比]({DEMO}#/eval?case=M11&arch=schema) | 把每笔订单都连接一份完整活动费用 | 先按活动汇总收入，左连接全部活动，包含无成交支出 |",
        "",
        "两份快照的 M11 活动都存在成交，原卷参考 SQL 按有成交的活动归集。零成交时的费用处理另由 [手算账本单测](../tests/test_planner.py) 复核，保留原卷用于版本对照。",
        "",
        f"**A01 实测。** {evidence.get('summary', '缺少归因结果，请检查运行。')}",
        "",
        "| 证据 | 结果行 | 可复查的观察 |",
        "|---|---:|---|",
        *[f"| {d['title']} | {d['count']} | {d['insight']} |" for d in evidence.get("drills", [])],
        "",
        "全部归因题都要核对主期、对照期和四组下钻。渠道或区域的净额变化须合计为总变化，原因和商品批次两张表的退款额分别须与总退款精确对账到分。订单级退款按商品行金额占比分摊到批次，余分按最大余数法分配。两张表描述同一批退款，不能把占比相加，也不能由相关性直接判定因果。",
        "",
        f"[回放 A01 的五条实际 SQL]({DEMO}#/ask) · [下钻实现](../backend/agent/attribution.py) · [受限统计计算](../backend/analysis/sandbox.py)",
        "",
        "## 5. 安全和自愈分开测量",
        "",
        "只有状态为 `blocked`，审计记录的请求编号相符、决策为 `block`、拦截层与预期一致，且没有 SQL、主表行或下钻输出，才计为命中。"
        + "通过的样本按层统计为"
        + "、".join(f"{LAYERS[k]} {v} 条" for k, v in sorted(layers.items()))
        + "。",
        "",
        "| 编号 | 场景 | 预期 → 实际 | 审计代码 | 结果 |",
        "|---|---|---|---|---|",
        *[
            f"| [{c['id']}]({DEMO}#/eval?case={c['id']}&arch=full) | {c['title']} | {LAYERS[c['layer']]} → {LAYERS.get(c['outcomes']['full']['layer'], '无')} | `{c['outcomes']['full']['code']}` | {_mark(c['outcomes']['full']['passed'])} |"
            for c in cases
            if c["category"] == "security"
        ],
        "",
        "R11 至 R15 扩展了注释混淆、嵌套字段授权、输入长度预算、公共表表达式和 Unicode 格式字符。超长问题只在合成题集中保存，真实请求的审计日志只记录指纹、决策和安全提示。所有红队样本都在本地仿真库内测试，覆盖范围有限。",
        "",
        "### 受控故障注入",
        "",
        "对同一条华东季度有效 GMV 查询分别注入五类故障。完整组调用与本机 Agent 相同的重编译函数，保留原指标和参数，重新接受只读审查。两套数仓都需实际触发修复，并与独立参考 SQL 的三个月份及金额逐行相等，才记作通过。每个故障仍只计一次。最多改写三次，策略拒绝直接终止。",
        "",
        "| 探针 | 故障 | 首次诊断 | 受影响的 SQL 片段 | 改写次数（主快照） | 双快照恢复 |",
        "|---|---|---|---|---:|---|",
        *[
            f"| {r['id']} | {r['title']} | {r['full']['detail']} | "
            f"`{r['trace']['before']}` → `{r['trace']['after']}` | "
            f"{r['full']['attempts']} | {_mark(r['full']['passed'])} |"
            for r in data["repairs"]
        ],
        "",
        "H03 使用合法但错误的支付状态，查询能执行却没有匹配行。重编译从已绑定的口径恢复正确状态，同时保留时间和地区。正常业务查询若本来就没有匹配行，系统保留原条件并报告空结果。",
        "",
        "在评测看板点「故障注入 → 查看修复」，可切换种子 42 和 73，核对各月金额并查看四份 SQL。应用查询通过左连接过滤全额退款，独立参考查询使用存在性判断，逐单转为整数分再相加。导出仅包含这组固定仿真 SQL，真实请求的审计日志不保存查询原文。",
        "",
        "[实验代码](../backend/eval/repair_trial.py) · [改写预算和再次审查](../backend/agent/healing.py)",
        "",
        "这五个探针反映已知正确计划受损后的恢复能力。它们无法给出未知 SQL 错误、生产超时或远程模型的自动修复成功率。",
    ]


def _section_retrieval(experiment: dict) -> list[str]:
    development = experiment["development"]
    holdout = experiment["holdout"]
    previous = holdout["methods"]["previous"]
    current = holdout["methods"]["full"]
    old, new = experiment["baseline_commit"], experiment["reranker_commit"]
    labels = {
        "bm25": "BM25",
        "cosine": "稀疏余弦",
        "rrf": "两路 RRF",
        "previous": "旧版重排",
        "full": "对象与单位重排",
    }
    names = experiment["titles"]
    changes = holdout["transitions"]

    def row(split: str, probe: dict, method: str) -> str:
        scores = probe["methods"][method]
        return (
            f"| {split} | {labels[method]} | {_score(scores['top1'])} | "
            f"{_score(scores['recall_at_3'])} | {scores['mrr']:.4f} |"
        )

    def miss(case: dict) -> str:
        ranks = case["rank"]
        candidates = "、".join(names[key] for key in case["top3"]["full"]) or "无"
        return (
            f"| {case['id']} | {case['question']} | {names[case['target']]} | "
            f"{ranks['previous'] or '未召回'} → {ranks['full'] or '未召回'} | {candidates} |"
        )

    return [
        "## 7. 新问法能否找对指标",
        "",
        f"独立保留集首位命中从 **{_score(previous['top1'])}** 升至 **{_score(current['top1'])}**。"
        f"逐题对照有 {len(changes['gained'])} 道变为首位，{len(changes['lost'])} 道从首位退后。"
        f"目标未进前三的题号为 {'、'.join(current['misses']) or '无'}。",
        "",
        f"每组各有 {holdout['total']} 道题，每项可执行指标各一题，在全部 {holdout['corpus_size']} 份定义和规则里排序。"
        "首位命中率看正确条目是否排第一，Recall@3 看能否进入前三。MRR 为正确名次倒数的均值，未返回计零。"
        "评分截在意图解析、依赖规则补齐和记忆介入之前。这里没有生成 SQL，两组题均不计入 50 题的 EX。",
        "",
        f"[开发集](../backend/eval/retrieval_questions.json) 参与规则设计。[独立保留集](../backend/eval/retrieval_holdout.json) "
        "由另一位只获得指标名称和定义的智能体单独编写，每题只标一个目标。"
        f"在[锁定排序逻辑与题集摘要]({BASE}/commit/{new})后首次读取保留题。"
        f"用[改动前代码]({BASE}/tree/{old})在独立目录重跑同一份题，保留[逐项旧排名](../backend/eval/retrieval_holdout_initial.json)。"
        "两组都是小规模合成问法，开发集成绩包含针对已知错误的调整，不能代表未知业务流量。",
        "",
        "| 样本 | 检索方法 | 首位命中 | Recall@3 | MRR |",
        "|---|---|---:|---:|---:|",
        *[
            row(split, probe, method)
            for split, probe in (("保留", holdout), ("开发", development))
            for method in labels
        ],
        "",
        "### 保留集全部首位失误",
        "",
        "| 题号 | 问法 | 目标口径 | 旧 → 新名次 | 当前前三条 |",
        "|---|---|---|---|---|",
        *[miss(case) for case in holdout["cases"] if case["rank"]["full"] != 1],
        "",
        "T03 区分整单退款与部分退款，目标是按原实付计算有效 GMV。退款相关词密集，重排把退款额推到了前面。"
        "T09 同时提到注册和次月支付，新规则偏向注册人数，把原先首位的留存率降到第二。"
        "这些错误保留在本轮报告中。将来若使用这些错题调整规则，需要另建未见问法再估计泛化表现。",
        "",
        f"独立保留集 SHA-256 为 `{holdout['sha256']}`。"
        "运行 [逐题比较器](../backend/eval/retrieval_comparison.py) 所在的一键评测即可复核，"
        "在 [评测看板](https://eason20050822.github.io/dataops-guard-agent/#/eval) 展开「独立口径检索」可切换样本与查看候选名次。",
    ]


def _section_budget(data: dict) -> list[str]:
    def row(category: str) -> str:
        group = [
            c
            for c in data["cases"]
            if c["category"] != "security" and (not category or c["category"] == category)
        ]
        direct, schema, full = (
            sum(c["outcomes"][option]["tokens"] for c in group)
            for option in ("direct", "schema", "full")
        )
        return f"| {LABELS.get(category, '全部业务题')} | {len(group)} | {direct:,} | {schema:,} | {full:,} | {(1 - full / direct) * 100:.2f}% |"

    return [
        "",
        "## 6. 上下文与复算方法",
        "",
        "输入量使用 [本地计数函数](../backend/agent/grounding.py) 估算。一个中文字符、标点、连续英文字母标识符或一至三位数字计为一个单位。下表包含问题、公开字段、注入的口径与示例。完整组的团队叫法先替换为标准名称。节省率按总量计算，公式为 `1 − 完整组输入量 / Direct 输入量`。",
        "",
        "| 题组 | 数量 | Direct | Schema | 完整架构 | 完整组节省 |",
        "|---|---:|---:|---:|---:|---:|",
        *[row(key) for key in (*LABELS, "")],
        "",
        "归因题需要更多关联表和对账规则，输入可能增加，负节省如实保留。离线引擎并未消费云端 Token。这里不含服务商分词差异、输出、重试和训练阶段反馈，不能用于推算账单。",
        "",
        "### 在新目录复算",
        "",
        "在仓库根目录激活 Python 虚拟环境并安装开发依赖后执行以下命令。评测会创建临时数据库，忽略日常问数记忆与远程模型配置。",
        "",
        "```powershell",
        "python -m backend.eval.run_dataops_eval",
        "python -m scripts.export_demo",
        "python -m backend.eval.run_dataops_eval --check",
        "python -m scripts.export_demo --check",
        "python -m pytest -q",
        "```",
        "",
        f"1. [生成器](../backend/warehouse/generator.py) 使用种子 {data['warehouse']['seed']} 和 {data['warehouse']['secondary_seed']} 分别创建两份快照，观测范围为 2024-01-01 至 2025-12-31。主快照有 {len(data['warehouse']['tables'])} 张表、{data['warehouse']['tables']['orders']:,} 笔订单。两份数据来自同一生成逻辑。",
        "2. [参考执行与评分器](../backend/eval/scoring.py) 单独执行手写 SQL。最多探测 201 行，超出 200 行时报题集错误。按目标列名取值，整数精确匹配，涉及小数时绝对容差为 0.011。时间序列和排名逐行比对，无序组通过一对一匹配保留重复行。归因资金对账额外使用 Decimal 精确求和。",
        "3. [实验入口](../backend/eval/run_dataops_eval.py) 写出结果及这份报告。[导出脚本](../scripts/export_demo.py) 使用新的空状态生成静态示例。`--check` 分别校验报告、结果和回放，回放忽略请求标识、审计时间与耗时。禁止手动修改生成物以改变分数。",
        "",
        *_section_retrieval(data["retrieval"]),
        "",
        "## 附录　35 道业务题逐项复核",
        "",
        "点击题号可查看每组的实际 SQL、执行状态和参考值。表中的双快照列只用于正式口径和记忆题。安全题见第 5 节。",
        "",
        "| 题号 | 问题 | Direct | Schema | 完整架构 | 双快照 |",
        "|---|---|---|---|---|---|",
        *[
            f"| [{c['id']}]({DEMO}#/eval?case={c['id']}&arch=full) | {c['question']} | "
            + " | ".join(
                _mark(c["outcomes"][key]["passed"]) for key in ("direct", "schema", "full")
            )
            + " | "
            + (
                _mark(c["outcomes"]["full"]["consistent"])
                if c["category"] in {"memory", "semantic"}
                else "—"
            )
            + " |"
            for c in data["cases"]
            if c["category"] != "security"
        ],
    ]


def render(data: dict) -> str:
    sections = (
        _section_summary,
        _section_history,
        _section_memory,
        _section_evidence,
        _section_budget,
    )
    return "\n".join(line for section in sections for line in section(data)) + "\n"
