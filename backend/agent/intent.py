"""Parse a bounded business vocabulary into typed slots, never free-form SQL."""

import re
from dataclasses import dataclass
from datetime import date

from backend.agent.calendar_window import WindowError, parse_window
from backend.models import Match
from backend.semantic_layer.catalog import literal_metrics
from backend.semantic_layer.facets import measurement_text
from backend.semantic_layer.search import normalize
from backend.warehouse.generator import CHANNELS, PRODUCTS, REGIONS

REVENUE = {"paid_gmv", "net_gmv", "valid_gmv"}
EXPLAINABLE = {
    "net_gmv",
    "paid_gmv",
    "refund_rate",
    "refund_amount",
    "shipping_delay",
    "avg_delivery",
}


class Clarify(ValueError):
    """Ask for a narrower scope instead of supplying an unrelated answer."""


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

    @property
    def scope(self) -> str:
        return " · ".join(
            filter(
                None,
                (
                    self.period,
                    self.region,
                    self.channel,
                    self.category,
                    self.sku,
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
    "refund_orders": r"退款(?:订单|单据|单|笔)(?:数|量)|多少(?:笔|单)退款",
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
    "buyers": r"买家数|购买人数|下单人数|付费(?:用户|客户|人数)|支付(?:用户|人数|买家)|成交人数",
    "cancel_rate": r"取消率",
    "order_count": r"订单量|订单数|下单量|支付单量|支付笔数|多少(?:笔|单|个)?(?:支付|已支付)?订单(?!实付|金额|收入|款)|订单有多少",
    "item_gmv": r"商品销售额|商品成交额|单品销售额",
    "paid_gmv": r"gmv|成交额|实付|实收金额|付款收入|销售额|支付金额|支付总额|营收|交易额|订单总额|营业额",
}
SUPPORTED_METRICS = frozenset(_PATTERNS)

_DIMENSIONS = {
    "月份": r"逐月|每月|按月|月度|分月|各月|月趋势|月走势|月均趋势|月份",
    "季度": r"按季|每季|各季|逐季|季度趋势|分季",
    "日期": r"逐日|按日|每日|按天|日度|每天|各天",
    "批次": r"批次",
    "原因": r"退款原因|退货原因|退款理由|各原因",
    "工单类型": r"工单(?:分类|类型|类别)|各类工单|按类型",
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


def _select_metric(q: str, matches: list[Match] | None) -> str:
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
        + r"(?![\d一二两三四五六七八九十年月日天周季])",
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


def _check_scope(q: str, metric: str) -> None:
    if re.search(
        r"城市|各市|省份|各省|[东西南北]京|上海|深圳|杭州|广州|成都|武汉|重庆|江苏|浙江|广东|华中|华西|东北|西南|西北",
        q,
    ):
        raise Clarify("用户只记录华东、华南、华北、西部四个区域，无法按省市查询。")
    # Defined exclusions are intrinsic to some canonical metrics (valid orders, etc.).
    scope = re.sub(
        r"(?:排除|剔除|不含|去掉)(?:测试(?:账号|用户|账户)(?:和|及|、)?)?(?:全额?退(?:款|单)?单?)",
        "",
        q,
    )
    scope = re.sub(r"(?:排除|剔除|不含|去掉)(?:测试(?:账号|用户|账户))", "", scope)
    if re.search(
        r"不含|去掉|不算|排除|以外|除外|剔除|除了|除去|不要|不包括|非(?:华东|华南|华北|西部|广告|推荐|社交|自然)",
        scope,
    ):
        raise Clarify("暂不支持该排除条件。请按区域、渠道或品类查看分组结果。")
    if re.search(r"(?:包含|包括|计入|只看|仅看|只统计)(?:所有|全部)?测试(?:用户|账号|账户)", q):
        raise Clarify("业务报表只统计正式用户，无法包含测试账号。")
    if re.search(r"(?:大于|小于|不低于|不少于|超过|[><=]|满|达到)(?:等于)?\d+", q):
        if metric == "high_value" and not re.search(
            r"(?:不少于|大于等于|达到|满|>=)2000(?![\d.])", q
        ):
            raise Clarify("高价值客户按期末近 90 天累计实付至少 2,000 元统计。")
        if metric not in {"high_value", "shipping_delay"}:
            raise Clarify("当前口径暂不支持自定义数值条件，请按标准口径查询。")
    if metric == "shipping_delay" and re.search(r"(?:超过|大于|>=?)(?!7天)\d+天", q):
        raise Clarify("履约延迟率固定按配送超过 7 天计算。")


def parse_intent(question: str, matches: list[Match] | None = None) -> Intent:
    q = re.sub(r"\s+", "", normalize(question)).replace("≥", ">=")
    q = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", q)
    if "响应" in q and any(word in q for word in ("客服", "工单", "首次", "时间", "时长")):
        raise Clarify("数仓只记录工单解决时长，无法计算首次响应时间。")
    metric = _select_metric(q, matches)
    if not metric:
        raise Clarify("请补充要看的指标，例如「2025 年按月净 GMV」或「各渠道复购率」。")
    # Excluding fully refunded orders changes the *population*, not the refund
    # amount. Treat it as a governed definition, never as a removable adjective.
    if re.search(r"(?:排除|剔除|不含|去掉)(?:测试(?:账号|用户|账户)(?:和|及|、)?)?全额?退", q):
        valid = {"paid_gmv": "valid_gmv", "order_count": "valid_orders", "aov": "valid_aov"}
        metric = valid.get(metric, metric)
        if metric not in {"valid_gmv", "valid_orders", "valid_aov", "repeat_rate"}:
            raise Clarify("排除全退订单仅支持有效 GMV、有效订单数、有效客单价和复购率。")
    _check_scope(q, metric)
    q = re.sub(r"推荐(?:一下|几个|一些|给我|(?=前[一二三四五六七八九十\d]+))", "", q)
    regions = [name for name in REGIONS if name in q]
    channel_text = re.sub("自然[月年日周季]", "", q)
    channels = [ch for ch in CHANNELS if ch in channel_text]
    categories = [c for c in ("数码", "家居", "美妆", "运动") if c in q]
    if any(len(values) > 1 for values in (regions, channels, categories)):
        raise Clarify("目前可筛选单个值，或按区域、渠道、品类展示全部分组。")
    region = regions[0] if regions else ""
    channel = channels[0] if channels else ""
    if channel == "广告" and "广告渠道" not in q and metric in ("campaign_roi", "campaign_spend"):
        channel = ""
    category = categories[0] if categories else ""
    skus = set(re.findall(r"[a-z]{2}-\d{2,}", q.upper(), flags=re.I))
    if len(skus) > 1:
        raise Clarify("一次支持筛选一个 SKU，也可以按 SKU 分组比较全店商品。")
    sku = next(iter(skus), "")
    if sku and sku not in {row[0] for row in PRODUCTS}:
        raise Clarify("商品库中没有这个 SKU，请核对商品编码。")
    view = q
    if region:
        view = re.sub(region + r"(?:地区|区域|大区|区|地域)?", "", view)
    if channel:
        view = re.sub(channel + r"(?:渠道)?", "", view)
    if category:
        view = re.sub(category + r"(?:品类|类目|类)?", "", view)
    dimensions = [name for name, pattern in _DIMENSIONS.items() if re.search(pattern, view)]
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
    if metric == "paid_gmv" and (category or sku):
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
    comparison = (
        "同比" if "同比" in q or "去年同期" in q else ("环比" if "环比" in q or attr else "")
    )
    attr = attr or (bool(comparison) and not dimension and metric in EXPLAINABLE)
    if attr and (metric not in EXPLAINABLE or category or sku):
        raise Clarify("归因支持按区域或渠道分析净 GMV、实付、退款额、退款率和配送时效。")
    if comparison and not attr and dimension not in {"月份", "季度"}:
        raise Clarify("请指定按月或按季度查看同比、环比趋势。")
    if attr and not re.search(r"20\d\d|q\d|季|月|天|日|周|星期|今年|去年|半年|二〇|二零", q):
        q += "2025q4"
    start, end, period = _window(measurement_text(q), metric)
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
    return Intent(
        metric,
        start,
        end,
        period,
        dimension,
        region,
        channel,
        category,
        sku,
        limit,
        attr,
        comparison,
        ascending,
        kind,
        settlement,
    )
