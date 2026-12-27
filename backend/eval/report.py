"""Render the checked-in experiment report from measured counters."""


def render(data: dict) -> str:
    lines = [
        "# DataOps-GuardAgent 经营分析与安全评测",
        "",
        f"本次 {data['version']} 运行包含 {len(data['cases'])} 道题，主数仓共 {data['warehouse']['rows']:,} 行。所有模型调用均关闭。",
        "",
        "| 方案 | EX | 双种子口径 | 多步归因 | 修复 | 安全拦截 | 上下文节省估算 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for item in data["architectures"]:
        values = [item["name"]]
        for key in ("ex", "semantic", "attribution", "repair", "security"):
            count = item[key]
            values.append(f"{count['passed']}/{count['total']} ({count['pct']:.2f}%)")
        lines.append("| " + " | ".join(values + [f"{item['savings']:.2f}%"]) + " |")
    lines += [
        "",
        "两种消融组不提供应用层检测器，恶意输入不提交到数据库。拦截率 0 表示没有产生拦截决策。所有可执行 SQL 始终经过只读执行器。",
        "",
        "## 逐题检查",
        "",
        "| 编号 | 提问 | 完整架构 | 核验依据 |",
        "|---|---|---|---|",
    ]
    for case in data["cases"]:
        verdict = "通过" if case["outcomes"]["full"]["passed"] else "需复核"
        lines.append(f"| {case['id']} | {case['question']} | {verdict} | {case['rationale']} |")
    return "\n".join(lines) + "\n"
