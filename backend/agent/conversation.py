"""Carry only typed analytical slots and catalogued group names across turns."""

import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, timedelta
from threading import Lock
from time import monotonic

from backend.agent.filters import BATCHES, REASONS, TICKET_TYPES, extract_items
from backend.agent.intent import Clarify, Intent, select_metric
from backend.agent.planner import CAMPAIGNS, ITEMS, TICKETS, TRAFFIC
from backend.agent.predicates import take_bound
from backend.models import ConversationTrace, Run
from backend.semantic_layer.catalog import by_id
from backend.semantic_layer.search import normalize
from backend.warehouse.generator import CHANNELS, PRODUCTS, REGIONS

REDACTED = "受策略保护的请求"
TEST_LABEL = "正式用户与含测试账号的模拟口径对照"
_TIME = re.compile(
    r"20\d\d|q\d|[一二三四\d]季度|\d月|[上下]半年|[今去]年|[本上]个?[月季周]|"
    r"(?:近|最近|过去)\d+|昨天|今天|国庆|双十|春节|元旦|618"
)
_VERSUS = re.compile(
    r"(?:相比|对比|较|跟|和|与|比)((?:20\d\d年?)?(?:q\d|第?[一二三四1-4]季度|\d{1,2}月))"
    r"(?:相?比(?:较)?|对比)?"
)
_SPLIT = re.compile(
    r"(?:按|每|分|各|逐|不同)(?:渠道|来源|区域|地区|大区|地域|月|日|天|季度?|年|品类|商品|"
    r"产品|sku|批次|活动|退款原因|工单类型)|趋势|走势|渠道拆分|渠道分布"
)
_GROUP = {"月份": "按月", "年份": "按年", "日期": "按日", "原因": "按退款原因"}
_CATALOG = {
    "渠道": CHANNELS,
    "区域": REGIONS,
    "品类": {p[2] for p in PRODUCTS},
    "商品": {p[1] for p in PRODUCTS},
    "SKU": {p[0] for p in PRODUCTS},
    "批次": BATCHES,
}
_POSITION = re.compile(
    r"(?:上轮|刚才|上面)?(?:排在|排名|排)?第([一二三四五六七八九]|[0-9]{1,3})"
    r"(?:名|个|款|行)?的?(渠道|区域|地区|品类|商品|sku|批次)"
)
_CUSTOMERS = re.compile(r"(?:这[批些]|那[批些]|上轮的?)(?:客户|用户|买家)|他们|她们")
_PERIOD_ONLY = re.compile(
    r"(?:20\d\d年?)?(?:q[1-4]|第?[一二三四1-4]季度|\d{1,2}月|[上下]半年)?"
    r"(?:华东|华北|华南|西部)?"
)
_COHORT = {
    "仓内首笔支付订单": "每位买家的仓内首笔支付订单",
    "本期首购买家": "本期首购买家的全部支付订单",
    "部分退款订单": "仅部分退款订单",
    "本期注册客户": "本期注册客户",
    "本期复购买家": "复购买家",
}
_RESET = re.compile(r"^(?:重新开始|重新问|新问题|另一个问题|换个话题|另外)[,，:：]?")
_INCLUDE = re.compile(
    r"(?:把|将)?测试(?:账号|账户|用户)(?:也)?(?:放进来|算进来|加进来|算上|纳入|计入|放进去)"
    r"|(?:包含|包括|算上|加上|加进|计入|加入|纳入|带上|含)(?:全部|所有)?测试(?:账号|账户|用户)"
)
_COMPARE_POPULATION = re.compile("对比|比较|对照|差异")
_EXCLUDE = re.compile(
    r"(?:排除|不含|不包括|剔除|去掉)测试(?:账号|账户|用户)|恢复正式口径|只看正式用户"
)
_PREFIX = re.compile(
    r"^(?:那么?|再|继续|改成|改为|改看|换成|换为|换到|换看|切换到|其中|还是|同样|沿用上次|"
    r"这些(?:客户|订单|商品|用户|渠道)?|这批(?:订单|客户|用户|商品)?|这款(?:商品|产品)?|它们?|这个指标|上面这些|[,，])+"
)


@dataclass(frozen=True)
class Snapshot:
    revision: int
    intent: Intent
    compare_tests: bool
    groups: tuple[str, ...]
    # Trace the public metric ID only. Never inherit a note, alias or stored SQL.
    reviewed_metric: str = ""


def _group_names(i: Intent, result: Run) -> tuple[str, ...]:
    """Only the local compiler guarantees display order and column semantics."""
    allowed = _CATALOG.get(i.dimension)
    if not allowed or result.model not in {"deterministic-sql", "reviewed-term"}:
        return ()
    names = tuple(row.get(i.dimension) for row in result.rows)
    if len(set(names)) != len(names) or any(name not in allowed for name in names):
        return ()
    return tuple(str(name) for name in names)


def _referent(q: str, previous: Snapshot, trace: ConversationTrace) -> str:
    matches = list(_POSITION.finditer(q))
    if len(matches) > 1:
        raise Clarify("请一次选择上一轮的一项分组。")
    if matches:
        match = matches[0]
        rank = int(match[1].translate(str.maketrans("一二三四五六七八九", "123456789")))
        dim = match[2].upper().replace("地区", "区域")
        if dim != previous.intent.dimension or not 1 <= rank <= len(previous.groups):
            raise Clarify("上轮没有对应的分组行，请给出具体名称或重新分组。")
        name = previous.groups[rank - 1]
        trace.referenced_entity = f"上轮第 {rank} 行 · {dim} · {name}"
        return q[: match.start()] + normalize(name) + q[match.end() :]
    for dim, selected in (("渠道", previous.intent.channel), ("区域", previous.intent.region)):
        marker = re.search(r"(?:这|那)个" + dim, q)
        if marker:
            if not selected:
                raise Clarify(f"请明确具体{dim}名称或上轮的分组行号。")
            trace.referenced_entity = f"上轮{dim} · {selected}"
            q = q[: marker.start()] + q[marker.end() :]
    return q


class Conversations:
    """A bounded, process-local CAS store. TTL starts at the last successful result."""

    def __init__(self, capacity: int = 256, ttl: float = 1800):
        self.capacity, self.ttl = capacity, ttl
        self._items: OrderedDict[str, tuple[float, Snapshot]] = OrderedDict()
        self._lock = Lock()

    def _lookup(self, sid: str) -> Snapshot | None:
        item = self._items.get(sid)
        if item and item[0] > monotonic():
            return item[1]
        self._items.pop(sid, None)
        return None

    def read(self, sid: str) -> Snapshot | None:
        with self._lock:
            return self._lookup(sid)

    def commit(
        self, trace: ConversationTrace, previous: Snapshot | None, intent: Intent, result: Run
    ) -> None:
        if trace.session_id is None:
            return
        groups = _group_names(intent, result)
        origin = result.contract_audit.contract.reviewed_metric if result.contract_audit else ""
        with self._lock:
            current = self._lookup(trace.session_id)
            if current is not previous:
                trace.stale = True
                trace.revision = current.revision if current else 0
                return
            trace.revision = trace.base_revision + 1
            trace.committed = True
            self._items[trace.session_id] = (
                monotonic() + self.ttl,
                Snapshot(trace.revision, intent, trace.compare_tests, groups, origin),
            )
            self._items.move_to_end(trace.session_id)
            while len(self._items) > self.capacity:
                self._items.popitem(last=False)


def requests_population_comparison(question: str) -> bool:
    """A copied standalone simulation must stay a simulation even without a session."""
    compact = re.sub(r"\s+", "", normalize(question))
    return TEST_LABEL in compact or bool(
        _INCLUDE.search(compact) and _COMPARE_POPULATION.search(compact)
    )


def trace_for(sid: str | None, previous: Snapshot | None, question: str) -> ConversationTrace:
    version = previous.revision if previous else 0
    return ConversationTrace(
        session_id=sid, resolved_question=question, base_revision=version, revision=version
    )


def _entity(i: Intent) -> str:
    if i.sku or i.batch:
        return " / ".join(filter(None, (i.sku, i.batch)))
    if i.metric in TRAFFIC:
        return "流量日报"
    if i.metric in ITEMS:
        return "商品明细"
    if i.metric in TICKETS:
        return "客服工单"
    if i.metric in CAMPAIGNS:
        return "营销活动"
    if i.metric in {"new_users", "retention", "high_value", "repeat_rate", "buyers", "arppu"}:
        return "用户群体"
    return "订单"


def _comparison(i: Intent) -> str:
    if i.reference:
        start = i.reference.first
        if start.month != i.reference.last.month:
            return f"相比 {start.year} Q{(start.month + 2) // 3}"
        if i.comparison == "较上月同期":
            return "相比上月同期"
        return f"相比 {start.year} 年 {start.month} 月"
    if i.equal_days:
        return f"相比前{i.equal_days}天"
    return i.comparison


def slots(i: Intent, compare_tests: bool) -> dict[str, str]:
    values = {
        "period": i.period,
        "region": i.region,
        "channel": i.channel,
        "metric": by_id(i.metric).title,
        "dimension": i.dimension,
        "entity": _entity(i),
        "category": i.category,
        "sku": i.sku,
        "batch": i.batch,
        "cohort": i.cohort,
        "day_class": i.day_class,
        "bound": i.bound.label if i.bound else "",
        "reason": i.reason_label,
        "ticket_type": i.ticket_type,
        "refund_kind": i.refund_kind,
        "date_basis": "按退款日" if i.settlement else "按工单创建日" if i.ticket_date else "",
        "comparison": _comparison(i),
        "population": TEST_LABEL if compare_tests else "",
        "rank": ("最低" if i.ascending else "前") + str(i.limit) if i.limit < 200 else "",
        "exclusive": "仅含" if i.exclusive else "",
        "series": i.series.label if i.series else "",
    }
    return {key: value for key, value in values.items() if value}


def bind(trace: ConversationTrace, previous: Snapshot | None, intent: Intent) -> None:
    trace.slots = slots(intent, trace.compare_tests)
    old = slots(previous.intent, previous.compare_tests) if previous else {}
    trace.inherited_slots = [
        k for k in trace.inherited_slots if k in old and old[k] == trace.slots.get(k)
    ]
    trace.overridden_slots = [k for k in old if k in trace.slots and old[k] != trace.slots[k]]
    trace.cleared_slots = [k for k in old if k not in trace.slots]
    if trace.inherited_slots:
        parts = _scope_parts(intent, trace.slots)
        if intent.comparison:
            parts.append(_comparison(intent))
        if intent.attribution and not intent.reference:
            parts.append("归因")
        if "rank" in trace.slots:
            parts.append(trace.slots["rank"])
        trace.resolved_question = " ".join(parts) + "？"
    if trace.compare_tests:
        trace.resolved_question = trace.resolved_question.rstrip("？?") + "，" + TEST_LABEL + "。"


def _scope_parts(i: Intent, values: dict[str, str]) -> list[str]:
    """Render names that the original business grammar can validate again."""
    result = []
    for key, label in values.items():
        if key in {
            "entity",
            "dimension",
            "comparison",
            "metric",
            "population",
            "exclusive",
            "rank",
        }:
            continue
        rendered = {
            "channel": label + "渠道",
            "cohort": _COHORT.get(label, label),
            "reason": "退款原因为" + label,
            "ticket_type": "工单类型为" + label,
            "day_class": "排除周六日" if label == "周一至周五" else label,
            "bound": "单笔" + label if label.startswith("实付金额") else label,
        }.get(key, label)
        if key in {"category", "sku", "batch"} and "exclusive" in values:
            rendered = "仅含" + rendered
        result.append(rendered)
    if "dimension" in values:
        result.append(_GROUP.get(i.dimension, "按" + i.dimension))
    if "metric" in values:
        whole = i.metric == "paid_gmv" and (i.sku or i.category or i.batch)
        result.append("整单实付 GMV" if whole else values["metric"])
    return result


def _remove_controls(q: str, carry: dict[str, str]) -> tuple[str, bool]:
    changed = False
    for pattern, keys in (
        (r"全站|全国|所有地区|全部区域|不限区域|区域不限|去掉区域筛选", ("region",)),
        (r"全渠道|所有渠道|全部渠道|不限渠道|渠道不限|去掉渠道筛选", ("channel",)),
        (r"不分组|不拆分|取消分组|只看总计|只看整体|看总数|看汇总", ("dimension", "rank")),
        (r"不对比|取消对比|只看本期", ("comparison",)),
        (r"全部品类|不限品类|去掉品类筛选", ("category",)),
        (r"去掉商品筛选|全部商品", ("sku", "batch", "category", "exclusive")),
        (r"取消排名|去掉排名", ("rank",)),
    ):
        if re.search(pattern, q):
            for key in keys:
                carry.pop(key, None)
            q = re.sub(pattern, "", q)
            changed = True
    return q, changed


def _baseline_label(part: str, i: Intent) -> str:
    """Resolve only an adjacent December/Q4 implicitly across a year boundary."""
    if part.startswith("20"):
        return part.upper()
    start = date.fromisoformat(i.start)
    previous_year = start.month == 1 and re.fullmatch(r"q4|第?[四4]季度|12月", part)
    year = start.year - 1 if previous_year else start.year
    return f"{year}年{part.upper()}"


def resolve(
    trace: ConversationTrace, previous: Snapshot | None, *, reviewed_term: bool = False
) -> str:
    """Resolve only a recognizable follow-up. Validate the result with the normal parser."""
    original = trace.resolved_question
    compact = re.sub(r"\s+", "", normalize(original)).rstrip("。?？!！")
    if re.search(r"不(?:排除|剔除|去掉)测试", compact):
        raise Clarify("请明确是否需要单独对照包含测试账号的模拟口径。")
    labelled = TEST_LABEL in compact
    compact = compact.replace(TEST_LABEL, "").rstrip(",，")
    excluded = bool(_EXCLUDE.search(compact))
    q = _EXCLUDE.sub("", compact)
    included = labelled or bool(_INCLUDE.search(q))
    if included and excluded:
        raise Clarify("请明确是否需要测试账号的模拟对照。")
    if included and not (labelled or _COMPARE_POPULATION.search(q)):
        raise Clarify("正式报表固定排除测试账号。可以单独问「加上测试账号对比」。")
    if excluded or included:
        q = _INCLUDE.sub("", q)
        q = re.sub(r"(?:对比|比较|对照)(?:一下)?(?:看看|看)?(?:呢|吗)?$", "", q)
    if "测试账号" in q or "测试用户" in q or "测试账户" in q:
        raise Clarify("请明确排除测试账号，或单独查看含测试账号的模拟对照。")
    trace.compare_tests = included
    if not previous and _POSITION.search(q):
        raise Clarify("当前会话没有可引用的分组，请先按维度问数。")
    if not previous or _RESET.match(q) or labelled:
        if included or _RESET.match(q):
            trace.resolved_question = _RESET.sub("", q) or "请指定对照指标"
        return trace.resolved_question

    i = previous.intent
    q = _referent(q, previous, trace)
    if _CUSTOMERS.search(q) and i.metric in {"high_value", "retention", "new_users", "repeat_rate"}:
        raise Clarify("上轮只返回客群统计，未保存客户名单。请明确新指标的客群筛选条件。")
    if "这款" in q and not i.sku:
        raise Clarify("上轮没有指定单个商品，请给出商品名或 SKU。")
    q = _PREFIX.sub("", q).rstrip("呢吗呀啊")
    q = re.sub(r"(?:拆开看|拆开|拆一下|拆分看|看看|看一下|差了多少|差多少)$", "", q)
    q = re.sub(r"^(?:看|只看|仅看|统计|只统计)", "", q)
    q = re.sub(r"^(?:以|用)(.*)口径$", r"\1", q)
    if q in {"渠道", "区域", "月份", "季度", "品类", "商品", "地区"}:
        q = "按" + q
    carry = slots(i, previous.compare_tests)
    q, cleared = _remove_controls(q, carry)
    targets = list(_VERSUS.finditer(q))
    if len(targets) > 1:
        raise Clarify("请一次指定一个对照期。")
    target = targets[0] if targets else None
    if target:
        q = q[: target.start()] + q[target.end() :]
    if re.search(r"(?:跟|与|和|比|对比|相比)上个?(?:季度?|月)(?:相?比)?", q):
        q = re.sub(r"(?:跟|与|和|对比|相比|比)上个?(?:季度?|月)(?:相?比)?", "环比", q)
    q = re.sub(r"(?:去年|上年)同期", "同比", q)
    if re.fullmatch(r"上个?(?:季度?|月)", q):
        anchor = date.fromisoformat(i.start)
        month = (anchor.month - 1) // 3 * 3 + 1 if "季" in q else anchor.month
        prior = anchor.replace(month=month, day=1) - timedelta(days=1)
        q = f"{prior.year}年" + (f"q{prior.month // 3}" if "季" in q else f"{prior.month}月")
    items = extract_items(q)
    view = items.text
    metric_text, bound = take_bound(view)
    metric = reviewed_term or bool(select_metric(metric_text))
    timed = bool(_TIME.search(view))
    if (
        timed
        and not (included or excluded or _PREFIX.match(compact))
        and (metric or not _PERIOD_ONLY.fullmatch(_SPLIT.sub("", view).rstrip("看")))
    ):
        # A complete question, including one with a yet-unknown team term,
        # must not acquire the metric from an unrelated earlier result.
        return original
    if i.series or i.months:
        raise Clarify("上轮有并列分组或离散月份，请在新问题中明确需要保留的范围。")
    if timed:
        carry.pop("period", None)
        carry.pop("comparison", None)
        if not re.search(r"20\d\d|[今去]年|近|过去|[本上]个?[月季周]", view):
            q = i.start[:4] + "年" + q
    if metric:
        carry.pop("metric", None)
    split = _SPLIT.search(view)
    if split:
        carry.pop("dimension", None)
        carry.pop("rank", None)
        if re.search(r"(?:按|各|分|不同)渠道", view):
            carry.pop("channel", None)
        if re.search(r"(?:按|各|分|不同)(?:区域|地区|地域|大区)", view):
            carry.pop("region", None)
    filters = {
        "region": any(r in view for r in REGIONS),
        "channel": any(c in re.sub("自然[年月日季周]", "", view) for c in CHANNELS),
        "category": any(c in view for c in ("数码", "家居", "美妆", "运动")),
        "sku": bool(items.sku),
        "batch": bool(items.batch),
        "reason": any(r in view for r in REASONS),
        "ticket_type": any(t in view for t in TICKET_TYPES),
        "refund_kind": bool(re.search("部分退款|全额退款", view)),
        "cohort": bool(re.search("首购|首笔|复购买家|本期注册|部分退款订单", view)),
        "bound": bool(bound),
        "day_class": bool(re.search("周末|周六|周日", view)),
        "date_basis": bool(re.search("退款日|下单日|订单日|工单创建日", view)),
        "rank": bool(re.search(r"top\d|前\d|最低|最高", view)),
    }
    for key, mentioned in filters.items():
        if mentioned:
            carry.pop(key, None)
    if any(
        filters[key] and i.dimension in dims
        for key, dims in (
            ("region", {"区域"}),
            ("channel", {"渠道"}),
            ("sku", {"商品", "SKU"}),
            ("category", {"品类"}),
            ("batch", {"批次"}),
        )
    ):
        carry.pop("dimension", None)
        carry.pop("rank", None)
    if filters["sku"] or filters["category"]:
        carry.pop("sku", None)
        carry.pop("category", None)
    compare = bool(target or re.search(r"同比|环比|去年同期|归因|为什么|为何|下钻", q))
    if compare:
        carry.pop("comparison", None)
    if not any((metric, timed, split, included, excluded, compare, cleared, *filters.values())):
        raise Clarify("请说明要调整的时间、区域、指标、筛选或分组。也可以开启新会话。")
    if included or excluded:
        carry.pop("population", None)
    trace.compare_tests = included or "population" in carry
    parts = _scope_parts(i, carry)
    if q:
        parts.append(q)
    baseline = carry.get("comparison", "")
    if target:
        baseline = "相比 " + _baseline_label(target[1], i)
    if baseline:
        parts.append(baseline)
    if (
        (baseline in {"环比", "同比"} or re.search(r"同比|环比|去年同期", q))
        and re.search(r"按(?:区域|渠道|地区)", "".join(parts))
        and "归因" not in q
    ):
        parts.append("归因")
    if "rank" in carry:
        parts.append(carry["rank"])
    trace.inherited_slots = list(carry)
    trace.resolved_question = " ".join(parts) + "？"
    return trace.resolved_question
