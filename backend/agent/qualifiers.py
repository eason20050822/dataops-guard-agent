"""Deterministic checks for units, cohorts and explicit conditions.

The compiler has a finite set of supported measures. A natural language
condition that cannot be preserved must not silently broaden the population.
"""

import re


class Clarify(ValueError):
    """Ask for a narrower scope instead of supplying an unrelated answer."""


class ChoiceRequired(Clarify):
    """An explicit population choice is required even with an external model."""


_AMOUNT = r"(?:实付(?:金额)?|支付(?:金额)?|成交额|销售额|gmv|订单金额|消费金额|实收金额)"
_REFUND_RATE = r"(?:退款|退货|退单)(?:单|订单)?(?:率|比例|占比)"
_MONEY_SHARE = re.compile(
    rf"(?:退款|退货)(?:总?金额|总?额).{{0,5}}占.{{0,5}}(?:{_AMOUNT}|总额)"
    rf"|{_REFUND_RATE}.{{0,4}}(?:按|以)?(?:(?:实付|支付|订单)?金额|成交额|销售额)"
    rf"|(?:按|以)(?:实付金额|支付金额|金额|成交额|销售额).{{0,6}}{_REFUND_RATE}"
)
_PER_PERSON = re.compile(
    rf"(?:平均)?每(?:一)?(?:人|(?:个|位|名)?(?:付费|支付|下单|成交)?(?:顾客|客户|用户|买家))(?:的)?(?:平均)?{_AMOUNT}"
    rf"|人均(?:的)?(?:实际)?{_AMOUNT}"
)
_PER_ORDER = re.compile(
    rf"(?:平均)?每(?:一)?(?:单|笔(?:订单)?)(?:的)?(?:平均)?{_AMOUNT}"
    rf"|订单(?:的)?平均{_AMOUNT}"
)
_NUMBER = r"(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十百千万]+)"
_THRESHOLD = re.compile(
    rf"(?:大于等于|小于等于|大于|小于|不低于|不少于|不高于|低于|高于|至少|至多|"
    rf"超过|不超过|[><=≤≥]+|不满|满|达到|上限(?:为)?|下限(?:为)?){_NUMBER}"
    rf"|{_NUMBER}(?:元|块|天|小时|笔|单|%)(?:以上|以下|以内|及以上|及以下)"
)
_HIGH_STANDARD = re.compile(
    r"(?:不少于|不低于|大于等于|至少|达到|满|>=)(?:2000(?![\d.])|两千|二千)(?:元)?"
    r"|(?:2000|两千|二千)元(?:及)?以上"
)
_DELAY_STANDARD = re.compile(r"(?:超过|大于|(?<![=<>])>)(?:七|7)天")


def refine_measure(q: str, base: str) -> str:
    """Disambiguate a broad alias when an explicit measurement unit qualifies it."""
    if (
        _HIGH_STANDARD.search(q)
        and re.search(r"累计|合计|实付|支付", q)
        and re.search(r"用户|客户|人数|买家|顾客", q)
    ):
        return "high_value"
    if "未部分退" in q:
        raise Clarify("请明确要保留未退款、全额退款还是部分退款的订单。")
    if re.search(r"未(?:曾)?全额退|没有全额退|并非全额退|非全额退", q):
        raise ChoiceRequired("未全额退款可能包含未退款单。请选择是否只统计已经发生部分退款的订单。")
    if _MONEY_SHARE.search(q):
        if re.search(r"全额|部分|按(?:支付)?订单数|按单[量数]|按笔数", q):
            raise Clarify("请选订单退款率或金额退款率，暂不支持混合分母。")
        return "refund_ratio"
    if re.search(r"退款率|退款比例|退款占比|退货率", q) and "部分" in q:
        raise Clarify("部分退款可查单量或金额。请明确分母，当前标准退款率包含全退与部分退款。")
    if (
        re.search(r"(?:部分|全额|全款)退款", q)
        and re.search(r"(?:支付)?订单[数量]|多少(?:笔|张|单)|单[数量]|笔数", q)
        and base in {"order_count", "refund_orders", "full_refunds"}
    ):
        return "refund_orders" if "部分退款" in q else "full_refunds"
    if base in {
        "aov",
        "valid_aov",
        "valid_orders",
        "order_count",
        "paid_gmv",
        "valid_gmv",
        "buyers",
        "arppu",
    }:
        per_person = bool(_PER_PERSON.search(q))
        per_order = bool(_PER_ORDER.search(q) or "客单价" in q or "单均" in q)
        if per_person and per_order:
            raise Clarify("人均以付费人数为分母，客单价以订单量为分母。请分开提问。")
        if per_person:
            if "有效" in q:
                raise Clarify("人均实付按全部支付用户计算。有效订单口径支持有效客单价。")
            return "arppu"
        if per_order:
            return "valid_aov" if "有效" in q else "aov"
    return base


def _validate_threshold(q: str, metric: str) -> None:
    # Remove only the approved comparator together with its own threshold.
    # A second, conflicting condition in the same question remains visible.
    if metric == "high_value":
        if re.search(r"订单(?:数|量)|单笔|每笔|单次|(?:几个|多少)(?:订单|笔|单)", q):
            raise Clarify("高价值按用户累计实付衡量，无法当成单笔达标的订单数。")
        if re.search(r"不满|未满|小于|低于|不足|最多|上限", q.replace("不低于", "")):
            raise Clarify("高价值客户按期末近 90 天累计实付至少 2,000 元统计。")
        q = _HIGH_STANDARD.sub("", q)
        if re.search(
            rf"(?:门槛|阈值|金额为|改为)(?:是|为|按|=)?{_NUMBER}|(?<!\d)(?!2000元|两千元|二千元){_NUMBER}元",
            q,
        ):
            raise Clarify("高价值客户按期末近 90 天累计实付至少 2,000 元统计。")
    if metric == "shipping_delay":
        if re.search(r"不超过|未超过|不到|至多|少于", q):
            raise Clarify("履约延迟率固定按配送超过 7 天计算。")
        q = _DELAY_STANDARD.sub("", q)
    if _THRESHOLD.search(q):
        if metric == "high_value":
            raise Clarify("高价值客户按期末近 90 天累计实付至少 2,000 元统计。")
        if metric == "shipping_delay":
            raise Clarify("履约延迟率固定按配送超过 7 天计算。")
        raise Clarify("当前口径暂不支持自定义数值条件，请按标准口径查询。")


def validate_scope(q: str, metric: str) -> None:
    """Reject unsupported predicates before any SQL is generated."""
    if re.search(
        r"城市|各市|省份|各省|[东西南北]京|上海|深圳|杭州|广州|成都|武汉|重庆|江苏|浙江|广东|华中|华西|东北|西南|西北",
        q,
    ):
        raise Clarify("用户只记录华东、华南、华北、西部四个区域，无法按省市查询。")
    scope = re.sub(
        r"(?:排除|剔除|不含|去掉)(?:测试(?:账号|用户|账户)(?:和|及|、)?)?(?:全额?退(?:款|单)?单?)",
        "",
        q,
    )
    scope = re.sub(r"(?:排除|剔除|不含|去掉)(?:测试(?:账号|用户|账户))", "", scope)
    if re.search(
        r"不含|去掉|不算|排除|以外|除外|剔除|除了|除去|除.{1,16}外|不要|不包括|不考虑|排掉"
        r"|(?:非|不看|不在)(?:华东|华南|华北|西部|广告|推荐|社交|自然)"
        r"|(?:未曾?|无|不曾?|没有|没)(?:发生过?|进行过?|申请过?)?(?:退款|退过款|退货|取消|下单|复购|工单)",
        scope,
    ):
        raise Clarify("暂不支持该排除条件。请按区域、渠道或品类查看分组结果。")
    if re.search(r"(?:包含|包括|计入|只看|仅看|只统计)(?:所有|全部)?测试(?:用户|账号|账户)", q):
        raise Clarify("业务报表只统计正式用户，无法包含测试账号。")
    if re.search(r"未(?:付[费款]|支付)|待(?:支付|付款)|尚未支付|支付失败|未成交", q):
        raise Clarify("订单只记录已支付和已取消，无法统计待支付或支付失败的订单。")
    if "取消" in q and metric != "cancel_rate":
        raise Clarify("支付订单数不包括已取消订单。当前可查询取消率，请改用该口径。")
    if re.search(
        r"日均|月均(?!趋势)|周均|年均|平均每(?:天|日|月|周|个?季度)|每(?:天|日|月|周)平均", q
    ):
        raise Clarify("暂不支持按自然周期求均值，建议改问按天、按月或按季度的明细。")
    if re.search(r"[pP](?:50|75|90|95|99)(?!\d)|分位|中位数|众数|标准差|方差|加权平均", q):
        raise Clarify("当前指标不提供分位数或自定义统计量，请使用口径库中的标准聚合。")
    if re.search(r"按周|按星期|每周|逐周|周度|自然周汇总|按小时|分小时|按时段", q):
        raise Clarify("分组支持日期、月份、季度和年份，暂不支持周或小时。")
    if re.search(
        r"(?:次日|隔日|次周|翌日|隔天|[一二三四五六七八九十\d]+[天日周])(?:的)?留存|(?:次日|次周)(?:付费|购买|下单)",
        q,
    ):
        raise Clarify("当前留存率只衡量注册用户在下一自然月是否再次支付。")
    if re.search(
        r"(?:复购|回购|重复购买)(?:用户|客户|人|买家)?(?:人数|数量|数|有多少人)|(?:多少|几个)(?:人|用户|买家)(?:有过|发生)?复购",
        q,
    ):
        raise Clarify("复购率衡量有效买家中复购的人数占比，暂不提供单独的复购人数。")
    if re.search(
        r"性别|年龄段|仓库(?:名|编号|地址|分组)|支付方式|支付渠道|支付类型|服装(?:类|商品|品类)?", q
    ):
        raise Clarify("数仓没有这项筛选维度。请使用口径库列出的字段。")
    if re.search(
        r"高价值|高消费|高净值|大客户|新增用户|新客|老客|复购(?:用户|客户|买家)|退款订单|退款用户",
        q,
    ):
        if re.search(
            r"(?:用户|客户|客群|新客|老客|买家|退款订单|大客户)(?:的|中|里|群体|所产生的)?(?:订单数|净?gmv|有效gmv|客单价|销售额|净收入|退款率|复购率|工单率|转化率|退款金额|履约延迟率)",
            q,
        ):
            raise Clarify("暂不支持用一项指标圈定人群再计算另一项指标，请分别查看两个口径。")
    _validate_threshold(q, metric)
