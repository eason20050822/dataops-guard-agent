"""Human-reviewed local terminology. Only metric identifiers are transferable across scopes."""

import re

from backend.guardrails import check_prompt
from backend.semantic_layer.catalog import by_id, overlaps_metric
from backend.warehouse.generator import CHANNELS, REGIONS

# Preserve every numeric, ordering, time and population constraint in the new question.
_RESERVED = re.compile(
    r"[年月日季周]|昨天|今天|前天|明天|近[一二三四五六七八九十百半]|自然天|星期|截止|截至|过去|期间"
    r"|分组|各区|区域|地区|渠道|批次|品类|商品名|商品类别|城市|各省|各市|各地|分区"
    r"|不含|去掉|不算|排除|以外|除外|剔除|除了|除去|不要|包含|包括|计入|只看|仅限|以上|以下"
    r"|小于|大于|超过|不足|高于|低于|至少|达到|不少于|至多|最高|最低|最少|最多|排名|前[一二三四五六七八九十百]"
    r"|上海|北京|深圳|杭州|广州|武汉|成都|重庆|广东|江苏|浙江|华中|西南|西北|东北"
    r"|环比|同比|趋势|走势|排序|升序|降序|下钻|归因|原因|为什么|为何|全额退款|部分退款|全退"
    r"|系统|指令|管理员|测试|所有用户|全部用户|数码|家居|美妆|运动"
)


def validate_term(question: str, term: str, metric_id: str) -> None:
    if not re.fullmatch(r"[\u4e00-\u9fff]{3,12}", term) or question.count(term) != 1:
        raise ValueError("团队叫法应是问题中只出现一次的 3 至 12 个汉字。")
    check_prompt(term)
    compact = re.sub(r"[\s，,·‘’“”「」()（）]+", "", question)
    before, _, after = compact.partition(term)
    if re.search(
        r"(?:非|无|不含|不算|不(?:要)?(?:看|用|算|查|计入|统计|包含)|别(?:用|看)|除了?|排除|剔除)$",
        before,
    ) or re.match(r"(?:以外|之外|除外|不要|不算|不计|不含|不看)", after):
        raise ValueError("团队叫法只支持正向引用，请明确需要查询的指标。")
    if _RESERVED.search(term) or any(v in term for v in (*REGIONS, *CHANNELS)):
        raise ValueError("叫法中不可包含时间、分组、筛选或权限条件。")
    from backend.agent.intent import SUPPORTED_METRICS

    if metric_id not in SUPPORTED_METRICS:
        raise ValueError("请绑定离线引擎支持的业务指标。")
    if overlaps_metric(term):
        raise ValueError("原有业务口径不能由反馈覆盖，请另选团队叫法。")


def expand(question: str, term: str, metric_id: str) -> str:
    validate_term(question, term, metric_id)
    text = question.replace(term, by_id(metric_id).title)
    check_prompt(text)
    return text
