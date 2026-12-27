"""Resolve named entities without letting a batch code become a calendar quarter."""

import re
from dataclasses import dataclass

from backend.agent.qualifiers import Clarify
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


def refund_reason(q: str) -> str:
    """Only a refund question can turn a delivery metric into a reason filter."""
    if not re.search(r"退款|退货|退了", q):
        return ""
    matches = {key for key in REASONS if key in q}
    if "履约延迟" in matches and not re.search(
        r"因(?:为)?履约延迟|履约延迟(?:导致|原因|引起|产生|的)?(?:了)?(?:退款|退货)|退款原因(?:为|是)?履约延迟",
        q,
    ):
        matches.discard("履约延迟")
    if not matches and re.search(
        r"(?:退款原因|退货原因|退款理由)(?:为|是|=)(?!什么|哪(?:[些种个]|几[种类])|啥)|因(?!为|[，。？,?])[^，。？,?]{2,8}(?:导致|引起|的)退款",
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


def filter_window_text(q: str) -> str:
    # A fact's date column is an axis choice, not an additional date on the calendar.
    return _TICKET_DATE.sub("", q)
