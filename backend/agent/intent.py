"""Parse a bounded business vocabulary into typed slots, never free-form SQL."""

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

from backend.models import Match
from backend.semantic_layer.search import normalize
from backend.warehouse.generator import CHANNELS, END, PRODUCTS, REGIONS, START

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

    @property
    def scope(self) -> str:
        return " · ".join(
            filter(None, (self.period, self.region, self.channel, self.category, self.sku))
        )


# More specific metrics precede broad phrases. No question ids or lookup of reference SQL.
_PATTERNS = {
    "high_value": r"高价值|高净值|高消费|大客户|实付(?:金额)?(大于等于|不少于|达到|满|>=)2000",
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
    "order_count": r"订单量|订单数|下单量|支付单量|支付笔数|多少(?:笔|单|个)?(?:支付|已支付)?订单|订单有多少",
    "item_gmv": r"商品销售额|商品成交额|单品销售额",
    "paid_gmv": r"gmv|成交额|实付|销售额|支付金额|支付总额|营收|交易额",
}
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
    "渠道": r"按渠道|分渠道|各渠道|不同渠道|渠道(?:的|对比|分布|贡献|排名|拆分)|获客来源|哪些渠道|哪个渠道",
}


def _window(q: str, metric: str) -> tuple[str, str, str]:
    if metric == "high_value":
        q = re.sub(r"2000(?=元|块|以上|及以上|$)", "", q)
    years = {int(y) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", q)}
    if any(year not in (2024, 2025) for year in years):
        raise Clarify("当前快照覆盖 2024 年 1 月至 2025 年 12 月，请选择这两年内的时间。")
    year = min(years) if years else (2024 if "去年" in q else END.year)
    literal_dates = re.findall(r"(20\d\d)[年/-](\d{1,2})[月/-](\d{1,2})(?:日|号)?", q)
    if literal_dates:
        if len(literal_dates) > 2:
            raise Clarify("一次可选择一个连续的时间区间。")
        try:
            first, last = (date(*map(int, t)) for t in (literal_dates[0], literal_dates[-1]))
        except ValueError:
            raise Clarify("日期不存在，请检查月份和天数。") from None
        if first > last:
            raise Clarify("开始日期不能晚于结束日期。")
        return str(first), str(last), str(first) if first == last else f"{first} 至 {last}"
    if len(years) > 1 and not re.search(r"2024年?(?:到|至|~|和|-|与)2025", q):
        raise Clarify("请指定一个时间范围，也可用同比对照上年。")
    if len(years) > 1 or "近两年" in q or "两年" in q:
        return str(START), str(END), "2024 至 2025 年"
    days = re.search(r"(?:近|最近|过去)(\d{1,3})(?:个自然日|天|日)", q)
    if days or metric == "high_value":
        n = int(days[1]) if days else 90
        if n < 1 or n > 731 or (metric == "high_value" and n != 90):
            raise Clarify("高价值客户使用近 90 天，其他天数需在快照范围内。")
        cutoff = date(year, 12, 31)
        if cutoff - timedelta(days=n - 1) < START:
            raise Clarify("请求时间早于 2024 年 1 月的仓库起点。")
        return str(cutoff - timedelta(days=n - 1)), str(cutoff), f"截至 {cutoff} 近 {n} 天"
    if "上季度" in q or "上个季度" in q:
        q += "q3"
    elif "本季度" in q or "本季" in q:
        q += "q4"
    q = re.sub(
        r"第?([一二三四1-4])季(?:度)?",
        lambda m: "q" + m[1].translate(str.maketrans("一二三四", "1234")),
        q,
    )
    quarters = re.findall(r"q(\d+)", q)
    if len(set(quarters)) > 1 and not any(t in q for t in ("环比", "相比", "对比", "较")):
        raise Clarify("请指定一个季度，或按季度查看全年趋势。")
    if quarters:
        num = int(quarters[0])
        if not 1 <= num <= 4:
            raise Clarify("季度只能是 Q1 到 Q4。")
        start, end = 3 * num - 2, 3 * num
        label = f"{year} Q{num}"
    elif match := re.search(r"(?<!\d)(\d{1,2})月|20\d\d-(\d{1,2})(?!\d)", q):
        start = end = int(match[1] or match[2])
        if not 1 <= start <= 12:
            raise Clarify("月份应在 1 到 12 之间。")
        label = f"{year} 年 {start} 月"
    elif any(word in q for word in ("上半年", "下半年")):
        start, end = (1, 6) if "上半年" in q else (7, 12)
        label = f"{year} 年" + ("上半年" if start == 1 else "下半年")
    elif "上月" in q or "本月" in q:
        start = end = 11 if "上月" in q else 12
        label = f"{year} 年 {start} 月"
    else:
        start, end, label = 1, 12, f"{year} 年"
    return str(date(year, start, 1)), str(date(year, end, calendar.monthrange(year, end)[1])), label


def parse_intent(question: str, matches: list[Match] | None = None) -> Intent:
    q = re.sub(r"\s+", "", normalize(question))
    if "响应" in q and any(word in q for word in ("客服", "工单", "首次", "时间", "时长")):
        raise Clarify("数仓只记录工单解决时长，无法计算首次响应时间。")
    metric = next((m for m, pattern in _PATTERNS.items() if re.search(pattern, q)), "")
    # An exact compound term resolves otherwise ambiguous broad words.
    if matches:
        refinements = {
            "paid_gmv": {"valid_gmv", "net_gmv", "item_gmv", "high_value", "arppu", "campaign_roi"},
            "order_count": {"valid_orders", "refund_orders", "full_refunds", "traffic_orders"},
            "aov": {"valid_aov"},
            "refund_amount": {"refund_ratio", "net_gmv"},
            "refund_rate": {"refund_ratio", "full_refund_rate"},
            "ticket_count": {"resolution", "satisfaction", "ticket_rate"},
        }
        for item in matches:
            if item.id not in _PATTERNS:
                continue
            names = (
                normalize(a).replace(" ", "").replace("的", "") for a in [item.title, *item.aliases]
            )
            if (not metric or item.id in refinements.get(metric, set())) and any(
                name in q.replace("的", "") for name in names
            ):
                metric = item.id
                break
    if not metric:
        raise Clarify("请补充要看的指标，例如「2025 年按月净 GMV」或「各渠道复购率」。")
    regions = [name for name in REGIONS if name in q]
    channels = [ch for ch in CHANNELS if ch in q]
    categories = [c for c in ("数码", "家居", "美妆", "运动") if c in q]
    if any(len(values) > 1 for values in (regions, channels, categories)):
        raise Clarify("目前可筛选单个值，或按区域、渠道、品类展示全部分组。")
    region = regions[0] if regions else ""
    channel = channels[0] if channels else ""
    if channel == "广告" and "广告渠道" not in q and metric in ("campaign_roi", "campaign_spend"):
        channel = ""
    category = categories[0] if categories else ""
    sku_match = re.search(r"([a-z]{2}-\d{2,})", q)
    sku = sku_match[1].upper() if sku_match else ""
    if sku and sku not in {row[0] for row in PRODUCTS}:
        raise Clarify("商品库中没有这个 SKU，请核对商品编码。")
    dimension = next((name for name, pattern in _DIMENSIONS.items() if re.search(pattern, q)), "")
    if not dimension and "渠道" in q and not channel:
        dimension = "渠道"
    if dimension == "区域" and region and not any(t in q for t in ("各区", "分区", "按区")):
        dimension = ""
    if dimension == "渠道" and channel:
        dimension = ""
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
    if attr and not re.search(r"20\d\d|q\d|季|月|天|今年|去年|半年", q):
        q += "2025q4"
    start, end, period = _window(q, metric)
    cap = re.search(r"(?:top|前|排名前)(\d{1,3})", q)
    limit = max(1, min(200, int(cap[1]))) if cap else 200
    if any(word in q for word in ("最高", "最低", "最多", "最少", "排名第一")) and not cap:
        limit = 1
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
        any(w in q for w in ("最低", "最少", "升序")),
    )
