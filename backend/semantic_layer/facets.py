"""Interpretable reranking signals for ambiguous business terms.

A bare noun such as “工单” identifies a topic, not whether the question asks
for a count, a share, a response time or a score. Extract independent cues
for the object and the requested measurement. No query IDs, data or examples
are available to this module.
"""

import re

# Expressions name economic concepts, not individual metric IDs. Shared cues
# deliberately qualify multiple documents. None of these is a SQL instruction.
_PATTERNS = {
    "order": r"订单|单子|下单|成交|交易|单量|每单|一单|每笔|支付成功|已支付",
    "payment": r"实付|支付|已付|付款|付费|成交|交易|花[了费]|付[过了]款|买[过了]|实收|收入|收款|货款|到账|销售|流水|gmv",
    "money": r"金额|钱|收入|货款|成交额|实付|收款|款项|实收|销售额|流水|营收|多少元|几元|多少[块万]|gmv",
    "orders": r"几[张笔单]|多少[张笔单]|单数|订单量|订单数|多少(?:个)?订单(?!实付|收入|金额|款)|(?:有|共)[几多]少笔|只算一笔|笔数|单量",
    "people": r"多少(?:位|名|个)?(?:人|客户|用户|买家|顾客)|几[位名人]|人数|人次|去重|客户数|用户数|买家数|(?:客户|用户|顾客|买家).{0,5}(?:多少|几个)(?!订单|元|块|钱|[笔件单])",
    "ratio": r"率|比[例重]|百分|[占有]比|占.{0,5}(?:成|多少|几|份)|几个点|几成|份额|所占|每.{0,8}(?:百|100)|[一1]百(?:元|单|笔|人)|占(?:了)?(?:实付|销售|订单)",
    "average": r"平均|均价|均值|单均|人均|均摊|摊到|每(?:一)?[单笔人]|客单",
    "per_user": r"每(?:个|位|名)?(?:付费|支付|下单|成交|活跃)?(?:顾客|客户|用户|买家|购买者)|每人|人均|按人|arppu",
    "refund": r"退款|退货|售后款|退钱|退回|退还|退[过了给掉出]|全退|退光|退清|退一部分|退多退少",
    "all_refunded": r"全额|全款退|全退|整[笔单].{0,6}退|全部退|退(?:回|还)?全部|一分不剩|退清|退光",
    "valid": r"有效|合格|去掉|不算|排除|剔除|不含|除外|不包括|去除|(?:没|未|非)(?:有)?(?:全额|退光|全退)|(?:保留|计入).{0,6}部分退",
    "net": r"净[额值收销实付成营交]|净gmv|扣[减除掉]|减去|扣完|扣了|冲减|冲销|抵[扣消]|减掉|减[了完]?退款|扣退",
    "refunded_share": r"按(?:照)?(?:(?:实付|订单|支付)?金额|成交额|销售额|实付额)|金额口径|(?:金额|款项|钱).{0,7}(?:占|比例|比重|退货率|退款率)|退.{0,6}占.{0,5}(?:付款|实付|支付|销售|成交|总额|收入)|(?:[百千]|100|1000)[块元]|退.{0,4}金额率",
    "repeat": r"复购|回购|重[复新]下单|二购|复买|重复购买|再次购买|再[次来]?[买购]|又买|买[了过]?[两二2]次|两次及以上|第二[次单笔]|至少.{0,4}[2二两].{0,3}[笔单次]",
    "high_spend": r"高价值|高净值|大客户|高消费|(?<!\d)(?:满|达到|>=|不少于|至少|以上|及以上)?(?:2000(?![\d.])|两千|二千)",
    "signup": r"注册|拉新|新增用户|新客|开通账号|创建账号",
    "retention": r"留存|次月|下个?月.{0,7}(?:下单|买|支付|消费)|仍[然有]|还在[付购消]|回访",
    "delivery": r"送达|签收|物流|履约|到货|配送|发货|收货",
    "delay": r"逾期|超期|拖延|延迟|迟到|延误|超时|超.{0,4}[7七]天|超过一周|一周以上",
    "duration": r"时[间长]|多[久长]|小时|[几多]少?天|天数|耗时|用时",
    "product": r"商品|产品|货品|品类|单品|sku|款式|批次|类目",
    "units": r"件数|件量|几件|多少件|销量|销售量|售出量|卖出量|出货量|数量|售出.{0,3}件",
    "margin": r"毛利|利润|进货成本|商品.{0,6}成本|(?:进价|单价|售价).{0,6}成本|赚[了多几]|赚取",
    "campaign": r"营销|投放|广告|推广|活动|投产|投入|roi|roas",
    "returns": r"回报|产出|投产|roi|roas|带回|带来.{0,5}(?:销售|成交|收入|元)|每(?:投入|花|投)",
    "cost": r"花[费了]|成本|费用|支出|预算|耗费|花销|花多少钱|投[入放]了|投放额",
    "ticket": r"工单|客服|客诉|售后单|服务单|结案|结单",
    "resolution": r"结[单案]|解决|处理|办结|完成工单|关[单闭]|处理完|完结",
    "score": r"满意|评分|打分|星级|平均分|评价|给.{0,9}分|几分|打了?多少",
    "traffic": r"流量|访问|浏览|访客|站点|网站|页面|(?:^|[^a-z])(?:pv|uv)(?![a-z])",
    "visitors": r"访客|独立访问|访问人数|访问人次|访客量|(?:^|[^a-z])uv(?![a-z])",
    "views": r"访问量|点击|打开.{0,5}次|浏览|访问.{0,6}次|访问总数|(?:^|[^a-z])pv(?![a-z])",
    "converted": r"转化|转成|转单|转为|变成订单|转成订单|下了单|下单",
    "cancelled": r"取消|撤销|撤单|放弃支付|未支付|未付款",
}

# An entry is (required evidence, supporting evidence). A document with a
# missing required feature receives no extra score; BM25 and RRF still apply.
_PROFILES = {
    "paid_gmv": ("payment money", "order"),
    "order_count": ("order orders", "payment"),
    "buyers": ("people payment", ""),
    "aov": ("average order", "money payment"),
    "arppu": ("average per_user", "payment money people"),
    "refund_amount": ("refund money", ""),
    "refund_orders": ("refund orders", "order"),
    "refund_rate": ("refund ratio", "order"),
    "refund_ratio": ("refund ratio refunded_share", "money"),
    "full_refund_rate": ("refund all_refunded ratio", "order"),
    "full_refunds": ("refund all_refunded orders", "order"),
    "valid_gmv": ("valid payment money", "refund all_refunded"),
    "valid_orders": ("valid order orders", "refund all_refunded"),
    "valid_aov": ("valid order average", "payment refund"),
    "net_gmv": ("net refund", "money payment"),
    "repeat_rate": ("repeat", "ratio payment"),
    "high_value": ("high_spend", "people payment"),
    "new_users": ("signup", "people"),
    "retention": ("retention signup", "ratio payment"),
    "avg_delivery": ("delivery duration", "average"),
    "shipping_delay": ("delivery delay", "ratio"),
    "item_gmv": ("product money", "units payment"),
    "units": ("product units", ""),
    "gross_profit": ("margin", "product money"),
    "margin_rate": ("margin ratio", "product money"),
    "campaign_roi": ("campaign returns", "money payment"),
    "campaign_spend": ("campaign cost", ""),
    "ticket_count": ("ticket", "orders"),
    "resolution": ("ticket resolution duration", "average"),
    "satisfaction": ("ticket score", "average"),
    "ticket_rate": ("ticket ratio", "order"),
    "visits": ("traffic views", ""),
    "visitors": ("traffic visitors", "people"),
    "traffic_orders": ("traffic converted", "orders"),
    "conversion": ("traffic converted ratio", "visitors"),
    "cancel_rate": ("cancelled ratio", "order"),
}

_SIGNALS = {name: re.compile(pattern) for name, pattern in _PATTERNS.items()}
_PROFILES_SETS = {
    k: (frozenset(a.split()), frozenset(b.split())) for k, (a, b) in _PROFILES.items()
}


_REFINEMENTS = {
    "paid_gmv": {
        "valid_gmv",
        "valid_aov",
        "aov",
        "arppu",
        "net_gmv",
        "item_gmv",
        "refund_amount",
        "refund_orders",
        "refund_ratio",
        "gross_profit",
    },
    "order_count": {
        "refund_orders",
        "full_refunds",
        "valid_orders",
        "traffic_orders",
        "ticket_count",
        "ticket_rate",
    },
    "buyers": {"high_value", "new_users", "repeat_rate", "retention", "arppu", "refund_amount"},
    "aov": {"valid_aov", "arppu"},
    "item_gmv": {"gross_profit", "margin_rate", "net_gmv"},
    "gross_profit": {"margin_rate"},
    "campaign_spend": {"campaign_roi", "gross_profit"},
    "ticket_count": {"resolution", "satisfaction", "ticket_rate"},
    "refund_amount": {
        "net_gmv",
        "refund_ratio",
        "valid_gmv",
        "valid_aov",
        "full_refunds",
        "refund_orders",
    },
    "valid_gmv": {"valid_aov", "valid_orders"},
    "refund_orders": {"full_refunds", "refund_rate", "full_refund_rate", "valid_orders"},
    "refund_rate": {"refund_ratio", "full_refund_rate"},
    "new_users": {"retention"},
    "visitors": {"conversion"},
    "traffic_orders": {"conversion"},
}


# “扣退前”和“扣退后”指向不同的金额。只抵消局部被否定的扣减动作，
# 保留后续子句中真正的退款与净额信号。
_DEDUCTION = (
    r"(?:扣减|扣除|扣掉|减去|减掉|扣)(?:任何|全部|所有)?(?:退款|退货款|售后款项?|退回金额)(?:金额)?"
)
_GROSS_QUALIFIER = re.compile(
    rf"(?:未|没有|尚未|不|无需|不用|别|不必|不要)(?:先|再|做)?{_DEDUCTION}|{_DEDUCTION}(?:以前|之前|前)"
)


def measurement_text(text: str) -> str:
    """Mask negated deductions so a partial phrase cannot flip gross to net."""
    return _GROSS_QUALIFIER.sub(" ", text)


def cues(text: str) -> frozenset[str]:
    text = measurement_text(text)
    return frozenset(name for name, pattern in _SIGNALS.items() if pattern.search(text))


def facet_scores(text: str) -> dict[str, float]:
    """A bounded, independent term-specificity bonus. It never executes or binds SQL."""
    observed = cues(text)
    scores = {
        key: 0.006 + 0.006 * len(required) + 0.003 * len(optional & observed)
        for key, (required, optional) in _PROFILES_SETS.items()
        if required <= observed
    }

    # A noun may identify a base fact while its qualifiers request a more
    # specific aggregate. De-emphasize base documents only when there is a
    # corresponding, fully supported alternative in this same query.
    for generic, alternatives in _REFINEMENTS.items():
        if generic in scores and alternatives.intersection(scores):
            scores[generic] = 0
    # Business subjects outrank incidental references to a transaction.
    if scores.get("refund_orders") and "ratio" not in observed:
        scores["refund_orders"] += 0.004
    return scores
