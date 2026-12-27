"""Resolve named entities without letting a batch code become a calendar quarter."""

import re
from dataclasses import dataclass

from backend.agent.qualifiers import ChoiceRequired, Clarify
from backend.warehouse.generator import END, PRODUCTS, START

# Closed vocabularies from the synthetic fact generator. The compiler checks them
# again, including when an Intent object is constructed without natural language.
BATCHES = frozenset(
    {"E25Q4"}
    | {
        f"N{year % 100}Q{quarter}"
        for year in range(START.year, END.year + 1)
        for quarter in range(1, 5)
    }
)
REASONS = ("履约延迟", "质量问题", "无理由", "规格不符")
TICKET_TYPES = ("物流催单", "售后退款", "商品咨询", "支付问题")
_PRODUCT_NAMES = {name: sku for sku, name, *_ in PRODUCTS}
_SKUS = frozenset(_PRODUCT_NAMES.values())
_CODE = re.compile(r"(?<![a-z])(?:sku[\s:：]*)?(?!uv|pv|vs)([a-z]{2})[-_－]?(\d{2,})(?!\d)")
_BATCH = re.compile(r"(?:批次(?:编号|号)?[\s:：]*)?([a-z]\d{2}q\d+)(?:\s*批次)?")
_TICKET_DATE = re.compile(
    r"(?:按|以)?工单(?:创建|提交|发起|登记|开单|产生)(?:日[期]?|时间)|(?:按|以)开单日"
    r"|(?:创建|新增|新建|提交|发起|开出|登记)了?的?(?:多少)?(?:个|件|张)?(?:客服|售后退款|物流催单|商品咨询|支付问题)?工单"
    r"|工单(?:新建|创建|提交|发起)(?:了多少|于)"
)


@dataclass(frozen=True)
class Items:
    text: str
    sku: str
    batch: str


def _only(values: set[str], kind: str) -> str:
    if len(values) > 1:
        raise Clarify(f"一次支持筛选一个{kind}，请分开提问或查看分组结果。")
    return next(iter(values), "")


def extract_items(q: str) -> Items:
    """Separate exact product codes, catalogue names and generated batch IDs."""
    batches = {m[1].upper() for m in _BATCH.finditer(q)}
    batch = _only(batches, "批次")
    if batch and batch not in BATCHES:
        raise Clarify("当前快照没有该批次，请先按批次查看销量。")
    text = _BATCH.sub(" ", q)
    skus = {f"{m[1].upper()}-{m[2]}" for m in _CODE.finditer(text)}
    text = _CODE.sub(" ", text)
    for name, code in _PRODUCT_NAMES.items():
        if name in text:
            skus.add(code)
            text = text.replace(name, " ")
    sku = _only(skus, " SKU")
    if sku and sku not in _SKUS:
        raise Clarify("商品库中没有这个 SKU，请核对商品编码。")
    return Items(text.strip(), sku, batch)


def reason_values(value: str | tuple[str, ...]) -> tuple[str, ...]:
    options = (value,) if type(value) is str else value
    if (
        type(options) is not tuple
        or not options
        or any(type(v) is not str or v not in REASONS for v in options)
        or len(set(options)) != len(options)
    ):
        raise Clarify("请选择不重复的已登记退款原因。")
    return options


def reason_condition(value: str | tuple[str, ...], *, prompt: bool = False) -> str:
    column = "refunds.reason" if prompt else "r.reason"
    options = reason_values(value)
    if len(options) == 1:
        return f"{column} = '{options[0]}'"
    names = ", ".join(f"'{v}'" for v in options)
    return f"{column} IN ({names})"


def refund_reason(q: str) -> str | tuple[str, ...]:
    """Only a refund question can turn a delivery metric into a reason filter."""
    if not re.search(r"退款|退货|退了", q):
        return ""
    matches = {key for key in REASONS if key in q}
    if matches and "或" in q:
        # A reason is a single-valued field per refund. Only an explicit
        # disjunction of complete, known labels can select several at once.
        reason = "(?:" + "|".join(REASONS) + ")"
        chain = re.search(rf"{reason}(?:或者?{reason})+", q)
        if not chain or "或" in (q[: chain.start()] + q[chain.end() :]):
            raise Clarify("退款原因只能用「或」连接已登记的完整名称。")
        values = tuple(re.split(r"或者?", chain.group()))
        unbound_split = re.search(r"分别|各自", q) and not re.search(
            r"按月|按日|逐月|逐日|每日|每月", q
        )
        if set(values) != matches or unbound_split or re.search(r"同时|都满足|按原因", q):
            raise Clarify("请指定一组可替代的退款原因，分别查看时可按退款原因分组。")
        return reason_values(values)
    if "履约延迟" in matches and not re.search(
        r"因(?:为)?履约延迟|履约延迟(?:导致|原因|引起|产生|的)?(?:了)?(?:退款|退货)|退款原因(?:为|是)?履约延迟",
        q,
    ):
        matches.discard("履约延迟")
    if not matches and re.search(r"物流(?:问题|原因)?(?:导致|引起|造成)的?(?:退款|退货)", q):
        raise ChoiceRequired(
            "退款原因中没有「物流」。可以只看登记为「履约延迟」的退款，或按原因分组核对。"
        )
    if not matches and re.search(
        r"(?:物流|配送|快递|发货|质量|价格|尺寸|缺货|包装|服务|库存|送达)(?:问题|原因)?(?:导致|引起|造成)(?:的|了)?(?:退款|退货)"
        r"|(?:退款原因|退货原因|退款理由)(?:为|是|=)(?!什么|哪(?:[些种个]|几[种类])|啥)|因(?!为|[，。？,?])[^，。？,?]{2,8}(?:导致|引起|的)退款",
        q,
    ):
        raise Clarify("可选退款原因包括履约延迟、质量问题、无理由和规格不符。")
    return _only(matches, "退款原因")


def ticket_filter(q: str) -> tuple[str, bool]:
    selected = _only({key for key in TICKET_TYPES if key in q}, "工单类型")
    if not selected and re.search(
        r"工单(?:类型|类别|分类)(?:为|是|=)(?!什么|哪(?:[些种个]|几[种类])|啥)", q
    ):
        raise Clarify("工单类型可选物流催单、售后退款、商品咨询和支付问题。")
    return selected, bool(_TICKET_DATE.search(q))


_NAMED_COHORT = re.compile(r"(新注册|本期注册|当期注册|复购|重复购买)的?(?:用户|客户|顾客|买家)")
_PURCHASE_MEASURE = re.compile(
    r"gmv|客单价|实付|支付金额|成交额|销售额|净收入|订单数|订单量|消费额"
)


def customer_scope(q: str) -> tuple[str, str]:
    """Separate an explicitly defined population from the metric it contributes."""
    populations = {
        "每位买家的仓内首笔支付订单": "仓内首笔支付订单",
        "本期首购买家的全部支付订单": "本期首购买家",
        "仅部分退款订单": "部分退款订单",
    }
    for phrase, cohort in populations.items():
        if phrase in q:
            remaining = q.replace(phrase, "", 1)
            if (
                any(other in remaining for other in populations)
                or _NAMED_COHORT.search(remaining)
                or re.search(r"首单|首购|首次购买|历[史来]|曾经|累计至今|所有年度|往年", remaining)
            ):
                raise Clarify("请一次选择一个订单群体。")
            return remaining, cohort
    if not _PURCHASE_MEASURE.search(q):
        return q, ""
    if re.search(r"首单(?:用户|买家|客户)|首购(?:用户|买家|客户)|首次购买的?(?:用户|客户)", q):
        raise ChoiceRequired("请区分仅统计每人第一笔订单，还是统计首购用户的全部订单。")
    cohorts = _NAMED_COHORT.findall(q)
    if not cohorts:
        return q, ""
    if len(cohorts) != 1 or re.search(r"历[史来]|曾经|累计至今|所有年度|往年", q):
        raise Clarify("请明确一个统计期内的注册客户或复购买家。")
    label = "本期注册客户" if "注册" in cohorts[0] else "本期复购买家"
    return _NAMED_COHORT.sub("", q), label


def previous_days(q: str) -> tuple[str, int]:
    """Return the declared lag. An explicit duration cannot be silently dropped."""
    pattern = r"(?:和|与|较|相比|对比|比)?(?:上一个|上个|上一|前一个)(\d{1,3})天(?:相比|对比|比较)?"
    spans = re.findall(pattern, q)
    if not spans:
        return q, 0
    if len(spans) != 1 or not 1 <= int(spans[0]) <= 366:
        raise Clarify("请指定一个可比较的前期天数。")
    return re.sub(pattern, "环比", q), int(spans[0])


def filter_window_text(q: str) -> str:
    # A fact's date column is an axis choice, not an additional date on the calendar.
    return _TICKET_DATE.sub("", q)
