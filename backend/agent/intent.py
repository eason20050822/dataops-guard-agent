"""Parse a bounded business vocabulary into typed slots, never free-form SQL."""

import re
from dataclasses import dataclass
from datetime import date

from backend.agent.calendar_pairs import Reference, take_reference
from backend.agent.calendar_window import WindowError, parse_window
from backend.agent.filters import (
    customer_scope,
    extract_items,
    filter_window_text,
    previous_days,
    refund_reason,
    ticket_filter,
)
from backend.agent.month_selection import MonthSelection, take_months
from backend.agent.predicates import Bound, take_bound, take_day_class
from backend.agent.qualifiers import Clarify, refine_measure, validate_scope
from backend.agent.segment_series import Series, split_series
from backend.models import Match
from backend.semantic_layer.catalog import literal_metrics
from backend.semantic_layer.facets import measurement_text
from backend.semantic_layer.search import normalize
from backend.warehouse.generator import CHANNELS, REGIONS

EXPLAINABLE = {
    "order_count",
    "net_gmv",
    "paid_gmv",
    "refund_rate",
    "refund_amount",
    "shipping_delay",
    "avg_delivery",
}


@dataclass(frozen=True)
class Intent:
    metric: str
    start: str = "2025-01-01"
    end: str = "2025-12-31"
    period: str = "2025 年"
    dimension: str = ""
    region: str = ""
    channel: str = ""
    category: str = ""
    sku: str = ""
    limit: int = 200
    attribution: bool = False
    comparison: str = ""
    ascending: bool = False
    refund_kind: str = ""
    settlement: bool = False
    batch: str = ""
    reason: str | tuple[str, ...] = ""
    ticket_type: str = ""
    ticket_date: bool = False
    asserted_direction: str = ""
    exclusive: bool = False
    cohort: str = ""
    equal_days: int = 0
    bound: Bound | None = None
    day_class: str = ""
    reference: Reference | None = None
    months: MonthSelection | None = None
    series: Series | None = None

    @property
    def reason_label(self) -> str:
        return self.reason if isinstance(self.reason, str) else "或".join(self.reason)

    @property
    def scope(self) -> str:
        return " · ".join(
            filter(
                None,
                (
                    self.period,
                    self.series.label if self.series else "",
                    self.region,
                    self.channel,
                    self.category,
                    self.sku,
                    self.batch,
                    "仅含所选明细" if self.exclusive else "",
                    self.cohort,
                    self.day_class,
                    self.bound.label if self.bound else "",
                    self.reason_label,
                    self.ticket_type,
                    "按工单创建日" if self.ticket_date else "",
                    self.refund_kind,
                    "按退款日" if self.settlement else "",
                ),
            )
        )


# More specific metrics precede broad phrases. No question ids or lookup of reference SQL.
_PATTERNS = {
    "high_value": r"高价值|高净值|高消费|大客户|实付(?:金额)?(大于等于|不少于|达到|满|>=)2000(?![\d.])",
    "retention": r"次月留存|月留存|留存率|次月回访",
    "repeat_rate": r"复购|回购率|重复购买|二次购买",
    "valid_aov": r"有效客单|有效订单均价",
    "valid_orders": r"有效(?:支付)?订单(?:数|量|有|共)|有效单量",
    "full_refund_rate": r"全(?:额|款)退(?:款|单|货)?(?:订单|单)?(?:率|比例|占比)",
    "full_refunds": r"全额退款(?:单|订单)(?:数|量)",
    "refund_ratio": r"(?:退款|退货)金额(?:占比|比率|率)|金额(?:口径)?(?:退款|退货)率|退款额占(?:实付|比)",
    "refund_rate": r"(?:退货|退款|退单)(?:订单|单|笔数)?(?:率|比例|占比)|退款订单占比",
    "refund_orders": r"退款(?:订单|单据|单|笔)(?:数|量)|多少(?:笔|单)退款|退款(?:了|有)?多少(?:笔|单|个订单)",
    "refund_amount": r"退款(?:金)?额|退款总额|退了多少钱|退货金额",
    "valid_gmv": r"有效(?:支付|实付|成交)?(?:gmv|交易额|成交额|销售额|金额|流水)|有效交易额",
    "net_gmv": r"净(?:支付|实付)?(?:gmv|交易额|收入|成交额|销售额|营收|额|流水)|扣除退款|扣掉退款|退款后",
    "shipping_delay": r"延迟率|延误率|超时率|履约超期|超[过出]?7天|履约延迟|延迟订单占比",
    "avg_delivery": r"配送时长|发货天数|配送天数|履约天数|送达天数|平均配送|平均物流",
    "campaign_roi": r"roi|roas|投产比|投入产出|投放回报",
    "campaign_spend": r"营销支出|活动花费|活动支出|投放费用",
    "resolution": r"解决时长|处理时长|处理耗时|结单时长|解决时间",
    "satisfaction": r"满意度|满意评分|客户评分",
    "ticket_rate": r"工单率|产生工单.*占比",
    "ticket_count": r"工单|客服单|客诉量",
    "conversion": r"转化率|转换率|访客转化|转单率",
    "traffic_orders": r"转化(?:订单|单|笔)数",
    "visitors": r"访客|(?:^|[^a-z])uv(?![a-z])",
    "visits": r"访问量|浏览量|访问次数|流量趋势|(?:^|[^a-z])pv(?![a-z])",
    "new_users": r"注册|新增(?:用户|客户)|新客数|拉新人数",
    "margin_rate": r"毛利率",
    "gross_profit": r"毛利|商品利润",
    "units": r"销量|销售量|售出件数|销售件数|卖出多少件",
    "arppu": r"arppu|付费(?:买家|用户)人均|人均实付",
    "aov": r"客单价|平均订单金额|单均实付|订单均价",
    "buyers": r"买家数|购买人数|下单人数|付费(?:用户|客户|人数)|支付(?:用户|客户|人数|买家)|成交人数",
    "cancel_rate": r"取消率",
    "order_count": r"订单量|订单数|下单量|支付单量|支付笔数|多少(?:笔|单|个)?(?:支付|已支付)?订单(?!实付|金额|收入|款)|订单有多少",
    "item_gmv": r"商品销售额|商品成交额|单品销售额",
    "paid_gmv": r"gmv|成交额|实付|实收金额|付款收入|销售额|支付金额|支付总额|营收|交易额|订单总额|营业额",
}
SUPPORTED_METRICS = frozenset(_PATTERNS)

_DIMENSIONS = {
    "年份": r"按年|每年|各年|逐年|分年|年度趋势|哪(?:个|一)?年",
    "月份": r"哪(?:个|一)?月|逐月|每个?月|按月|月度|分月|各月|月趋势|月走势|月均趋势|月份",
    "季度": r"哪(?:个|一)?季|按季|每季|各季|逐季|季度趋势|分季",
    "日期": r"哪(?:一)?[天日]|逐日|按日|每日|按天|日度|每天|各天",
    "批次": r"批次",
    "原因": r"退款原因|退货原因|退款理由|各原因",
    "工单类型": r"工单(?:分类|类型|类别)|各类工单|(?:按|分)类型",
    "SKU": r"sku(?![-\w]?\d)",
    "品类": r"品类|商品类别|产品类别|各类商品",
    "商品": r"按(?:商品|产品)|各(?:商品|产品)|单品排行|(?:商品|产品|单品)(?:销量|销售额)?(?:排名|top|排行|前\d)|(?:销量|销售额).*(?:商品|产品)|畅销",
    "活动": r"按活动|各活动|活动排名|营销活动的",
    "区域": r"按(?:地区|大?区|地域)|分(?:地区|区域|大区)|各(?:地区|地|大?区|区域)|区域|地区|大区|地域",
    "渠道": r"按渠道|分渠道|各渠道|不同渠道|渠道(?:和|与|的|对比|分布|贡献|排名|拆分)|获客来源|哪些渠道|哪个渠道",
}


def _window(q: str, metric: str) -> tuple[str, str, str]:
    try:
        return parse_window(q, metric)
    except WindowError as exc:
        raise Clarify(str(exc)) from None


def select_metric(q: str, matches: list[Match] | None = None) -> str:
    q = measurement_text(q)
    fallback = next((m for m, pattern in _PATTERNS.items() if re.search(pattern, q)), "")
    if not matches:
        return fallback
    supported = {hit.id for hit in matches} & SUPPORTED_METRICS
    literals = {k: length for k, length in literal_metrics(q).items() if k in supported}
    if not literals:
        return fallback
    if len(literals) > 1:
        # A fact used as the population is not a second requested measure.
        if "order_count" in literals and re.search(r"已支付订单(?:关联|中|所|对应|产生|的)", q):
            literals.pop("order_count")
        if len(literals) > 1 and re.search(r"和|及|与|差[额值]|减去|分别|以及|对比|、|同时", q):
            raise Clarify("问题涉及多个独立指标，请分开提问以免混用口径。")
        if fallback in literals:
            return fallback
    literal = max(literals, key=literals.get)
    # A broad alias like GMV must not replace an otherwise specific phrase.
    if (
        fallback
        and fallback != literal
        and literal in {"paid_gmv", "order_count", "ticket_count", "buyers"}
    ):
        if fallback in {
            "high_value",
            "valid_gmv",
            "net_gmv",
            "valid_orders",
            "valid_aov",
            "arppu",
            "refund_ratio",
            "refund_orders",
            "aov",
            "satisfaction",
            "resolution",
            "ticket_rate",
            "item_gmv",
        }:
            return fallback
    return literal


def _rank(q: str) -> tuple[int, bool]:
    number = r"(\d+|[零一二两三四五六七八九十]+)"
    cap = re.search(
        r"(?:top|前(?!天|日)|最[高低多少]的?)"
        + number
        + r"(?![\d零一二两三四五六七八九十]|个?(?:自然)?[年月日天周季])",
        q,
    )
    ascending = any(
        w in q for w in ("最低", "最少", "升序", "从低到高", "由低到高", "从小到大", "由小到大")
    )
    if not cap:
        return (1 if re.search(r"最[高低多少]|排名第一", q) else 200), ascending
    raw = cap[1].translate(str.maketrans("零一二两三四五六七八九", "01223456789"))
    if re.fullmatch(r"\d?十\d?", raw):
        left, right = raw.split("十")
        n = 10 * int(left or "1") + int(right or "0")
    elif raw.isdigit():
        n = int(raw)
    else:
        raise Clarify("排名数量请使用 1 到 200 的数字。")
    if not 1 <= n <= 200:
        raise Clarify("排名最多返回 200 行，请缩小查询范围。")
    return n, ascending


def _asserted_direction(q: str) -> str:
    """Distinguish a stated direction from an open question or mixed hypothesis."""
    if re.search(
        r"是否|有没有|有无|会不会|可能|假如|如果|尚未|并未|没有|不再|还没|吗|么样|还是|未[曾能]?出现|不[升降增减]",
        q,
    ):
        return ""
    up = re.search(r"上升|增长|上扬|上涨|升高|飙升|增加|走高", q)
    down = re.search(r"下降|下滑|降低|回落|下跌|减少|走低", q)
    if bool(up) == bool(down):
        return ""
    return "上升" if up else "下降"


def parse_intent(question: str, matches: list[Match] | None = None) -> Intent:
    items = extract_items(normalize(question))
    sku, batch = items.sku, items.batch
    q = re.sub(r"\s+", "", items.text).replace("≥", ">=").replace("≤", "<=")
    q = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", q)
    if "响应" in q and any(word in q for word in ("客服", "工单", "首次", "时间", "时长")):
        raise Clarify("数仓只记录工单解决时长，无法计算首次响应时间。")
    q, equal_days = previous_days(q)
    q, target = take_reference(q)
    q, months = take_months(q)
    if target and equal_days:
        raise Clarify("指定基期与前一等长区间不能同时使用。")
    q, cohort = customer_scope(q)
    q, day_class = take_day_class(q)
    q, bound = take_bound(q)
    q = re.sub(r"(?:扣除|扣掉|减去)(?:全额|全款)退款(?:订单|单)?后?", "剔除全额退款单", q)
    reason = refund_reason(q)
    ticket_type, ticket_date = ticket_filter(q)
    reason_text = reason if isinstance(reason, str) else "或".join(reason)
    if reason_text:
        q = q.replace("或者", "或")
    metric_text = q.replace(reason_text, "") if reason_text else q
    if ticket_type:
        metric_text = metric_text.replace(ticket_type, "")
    metric = refine_measure(metric_text, select_metric(metric_text, matches))
    if (
        reason
        and re.search(r"(?:退[款货]的?)?(?:订单|单据)(?:总数|数量|数|量)|退[款货]单量", metric_text)
        and not re.search(r"金额|退款额|实付|gmv|占比|率|比例", metric_text)
    ):
        metric = "full_refunds" if "全额退款" in metric_text else "refund_orders"
    if bound:
        if bound.field == "退款金额" and metric == "order_count":
            metric = "refund_orders"
        if (
            bound.field in {"解决时长", "满意度"}
            and "工单" in q
            and "订单数" not in q
            and metric == "order_count"
        ):
            metric = "ticket_count"
        bound.check(metric)
    if not metric and re.search(
        r"(?:退款原因|退款理由|退货原因)(?:是?什么|有哪些|是哪(?:[些种个]|几[种类])|分布|统计|都有哪些|是啥)",
        q,
    ):
        metric = "refund_orders"
    if not metric:
        raise Clarify("请补充要看的指标，例如「2025 年按月净 GMV」或「各渠道复购率」。")
    # Excluding fully refunded orders changes the *population*, not the refund
    # amount. Treat it as a governed definition, never as a removable adjective.
    if re.search(r"(?:排除|剔除|不含|去掉)(?:测试(?:账号|用户|账户)(?:和|及|、)?)?全额?退", q):
        valid = {"paid_gmv": "valid_gmv", "order_count": "valid_orders", "aov": "valid_aov"}
        metric = valid.get(metric, metric)
        if metric not in {"valid_gmv", "valid_orders", "valid_aov", "repeat_rate"}:
            raise Clarify("排除全退订单仅支持有效 GMV、有效订单数、有效客单价和复购率。")
    validate_scope(measurement_text(q), metric)
    q = re.sub(r"推荐(?:一下|几个|一些|给我|(?=前[一二三四五六七八九十\d]+))", "", q)
    regions = [name for name in REGIONS if name in q]
    channel_text = re.sub("自然[月年日周季]", "", q)
    channels = [ch for ch in CHANNELS if ch in channel_text]
    categories = [c for c in ("数码", "家居", "美妆", "运动") if c in q]
    if len(categories) > 1:
        raise Clarify("目前可筛选单个品类，或按品类展示全部分组。")
    series = split_series(q, regions, channels)
    region = regions[0] if len(regions) == 1 else ""
    channel = channels[0] if len(channels) == 1 else ""
    if (
        channel == "广告"
        and metric in ("campaign_roi", "campaign_spend")
        and not re.search(
            r"广告渠道|渠道(?:为|是|选|等于|=)?广告|(?:只看|仅看|仅统计|限定|筛选|只统计)广告", q
        )
    ):
        channel = ""
    category = categories[0] if categories else ""
    exclusive = bool(
        (sku or batch or category) and re.search(r"(?:仅|只)(?:包含|含有|含|有这款)", q)
    )
    if (
        category
        and not sku
        and metric in {"refund_rate", "full_refund_rate", "refund_orders"}
        and not re.search(r"订单|整单|支付单|含有?|包含", q)
    ):
        raise Clarify("数仓只记录整单退款。请明确是否统计含该品类商品的订单退款率。")
    if ticket_date and re.search(r"按(?:订单|下单)日", q):
        raise Clarify("请只选下单日或工单创建日作为工单统计日期。")
    if reason and metric not in {"refund_amount", "refund_orders", "full_refunds"}:
        raise Clarify("按原因筛选仅支持退款金额和退款单量，请单独查询。")
    if (ticket_type or ticket_date) and metric not in {
        "ticket_count",
        "resolution",
        "satisfaction",
    }:
        raise Clarify("工单类型与创建日只适用于工单数、解决时长和满意度。")
    view = series.without_members(q) if series else q
    if region:
        view = re.sub(region + r"(?:地区|区域|大区|区|地域)?", "", view)
    if channel:
        view = re.sub(channel + r"(?:渠道)?", "", view)
    if category:
        view = re.sub(category + r"(?:品类|类目|类)?", "", view)
    if reason:
        view = re.sub(r"退款原因(?:为|是)?" + reason_text, "", view)
    if ticket_type:
        view = re.sub(r"工单(?:类型|类别)(?:为|是)?" + ticket_type, "", view)
    dimensions = [name for name, pattern in _DIMENSIONS.items() if re.search(pattern, view)]
    if (
        not dimensions
        and "2024" in q
        and "2025" in q
        and re.search(r"分别|对比|比较|每年|按年|各年", q)
    ):
        dimensions.append("年份")
    if "渠道" in view and not channel and "渠道" not in dimensions:
        dimensions.append("渠道")
    if len(dimensions) > 1 and not re.search(r"归因|为什么|下钻|为何|找原因|根因|拖累|怎么回事", q):
        raise Clarify("当前单次问数支持一个分组维度，请选择区域、渠道或时间等其中一项。")
    dimension = dimensions[0] if dimensions else ""
    if not dimension and any(t in q for t in ("趋势", "走势", "变化曲线", "时间序列")):
        dimension = "月份"
    if not dimension and metric == "retention" and not re.search(r"\d{1,2}月", q):
        dimension = "月份"
    if dimension in {"品类", "商品", "SKU", "批次"} and metric == "paid_gmv":
        metric = "item_gmv"
    if metric == "paid_gmv" and (category or sku or batch):
        if not re.search(
            r"整单|整笔订单|整张订单|订单总额|订单总实付|订单(?:的)?实付(?:额|金额|gmv)", q
        ):
            metric = "item_gmv"
    attr = any(
        t in q
        for t in (
            "为什么",
            "为何",
            "归因",
            "找原因",
            "根因",
            "分析原因",
            "下滑",
            "下跌",
            "异常",
            "飙升",
            "拖累",
            "怎么回事",
            "下钻",
            "贡献度",
        )
    )
    dual = "同比" in q and "环比" in q
    if dual and (
        attr
        or target
        or equal_days
        or q.count("同比") != 1
        or q.count("环比") != 1
        or not re.search(r"同比(?:和|及|与|以及|、|,)?环比|环比(?:和|及|与|以及|、|,)?同比", q)
        or dimension not in {"", "月份", "季度"}
    ):
        raise Clarify("同比和环比同时查看时，请指定完整月份或季度，并移除额外分组或归因。")
    explicit_previous = bool(
        re.search(r"(?:相比|对比|较)(?:上个?季度?|上个?月|q[1-4]|第?[一二三四1-4]季度)", q)
    )
    comparison = (
        "同比"
        if "同比" in q or "去年同期" in q
        else ("环比" if "环比" in q or attr or explicit_previous else "")
    )
    if dual:
        comparison = "同比和环比"
    if series and (
        attr or target or comparison or dimension not in {"日期", "月份", "季度", "年份"}
    ):
        raise Clarify("并排对照请明确按日、月、季或年展示，不同时混用归因和跨期基准。")
    if target and (metric not in EXPLAINABLE or dimension not in {"", "渠道", "区域"}):
        raise Clarify("指定对照期支持单项订单指标，贡献维度可选渠道或区域。")
    if target and ((dimension == "渠道" and channel) or (dimension == "区域" and region)):
        raise Clarify("请移除与贡献维度相同的单值筛选。")
    attr = (
        attr
        or bool(target)
        or (not dual and bool(comparison) and not dimension and metric in EXPLAINABLE)
    )
    if attr and (
        metric not in EXPLAINABLE
        or category
        or sku
        or batch
        or reason
        or ticket_type
        or ticket_date
        or cohort
        or day_class
        or bound
    ):
        raise Clarify(
            "归因支持按区域或渠道分析净 GMV、实付、支付订单数、退款额、退款率和配送时效。"
        )
    if attr and set(dimensions).difference({"区域", "渠道", "月份", "批次", "SKU", "原因", "商品"}):
        raise Clarify("归因可下钻区域、渠道、月份、退款原因和商品批次。请移除其他分组。")
    if attr and not region and not channel and {"区域", "渠道"}.issubset(dimensions):
        raise Clarify("每次归因展示一个贡献维度，请选择区域或渠道。")
    if attr and "渠道" in dimensions and not channel:
        dimension = "渠道"
    if comparison and not dual and not attr and dimension not in {"月份", "季度", "年份"}:
        raise Clarify("请指定按月或按季度查看同比、环比趋势。")
    has_window = re.search(
        r"20\d\d|q\d|季|月|天|日|周|星期|今年|去年|半年|二〇|二零|元旦|国庆|春节|双十|618", q
    )
    if batch and not has_window:
        q += "20" + batch[1:].lower()
    if attr and not has_window:
        q += "2025q4"
    start, end, period = _window(filter_window_text(measurement_text(q)), metric)
    if dual and not dimension:
        a, b = date.fromisoformat(start), date.fromisoformat(end)
        if a.year == b.year and a.month == b.month:
            dimension = "月份"
        elif a.year == b.year and a.month % 3 == 1 and b.month == a.month + 2:
            dimension = "季度"
        else:
            raise Clarify("同时查看同比和环比时，请指定一个月、一个季度，或明确按月、按季度查看。")
    if months:
        if attr or comparison or cohort or dimension in {"季度", "年份"}:
            raise Clarify("多月筛选仅支持本年单次统计或分月查看，不能与其他基期或客群定义混用。")
        period = months.label(start, end)
    reference = None
    if target:
        requested = "同比" if "同比" in q or "去年同期" in q else "环比" if "环比" in q else ""
        reference, comparison = target.resolve(start, end, requested)
    if equal_days and (
        not attr or (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 != equal_days
    ):
        raise Clarify("当前区间与指定前期的天数不一致，请使用等长的两个区间。")
    limit, ascending = _rank(q)
    if (
        dimension == "日期"
        and limit == 200
        and (date.fromisoformat(end) - date.fromisoformat(start)).days >= 200
    ):
        raise Clarify("逐日结果可能超过安全上限 200 行，请缩短日期范围或改为按月统计。")
    settlement = bool(re.search(r"退款(?:日期|日|时间|入账)|退款发生|按资金日|按入账日", q))
    kind = ""
    if metric in {"refund_amount", "refund_orders"}:
        if re.search(r"(?:全额|全款)退款", q):
            kind = "全额退款"
        elif "部分退款" in q:
            kind = "部分退款"
    if (settlement or kind) and (
        attr or metric not in {"refund_amount", "refund_orders", "full_refunds"}
    ):
        raise Clarify("按退款日或退款类型筛选仅支持查询退款金额和单量。")
    if limit < 200 and not dimension and metric in {"units", "item_gmv", "gross_profit"}:
        dimension = "商品"
    if not dimension and limit < 200:
        raise Clarify("请指定按商品、区域、渠道或时间等哪个维度排名。")
    return Intent(
        metric=metric,
        start=start,
        end=end,
        period=period,
        dimension=dimension,
        region=region,
        channel=channel,
        category=category,
        sku=sku,
        limit=limit,
        attribution=attr,
        comparison=comparison,
        ascending=ascending,
        refund_kind=kind,
        settlement=settlement,
        batch=batch,
        reason=reason,
        ticket_type=ticket_type,
        ticket_date=ticket_date,
        asserted_direction=_asserted_direction(q) if attr else "",
        exclusive=exclusive,
        cohort=cohort,
        equal_days=equal_days,
        bound=bound,
        day_class=day_class,
        reference=reference,
        months=months,
        series=series,
    )
