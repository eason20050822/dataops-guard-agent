"""Data access policy shared by the natural-language, AST and database gates."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

Layer = Literal["intent", "sql", "pii"]
TABLES = frozenset(
    {
        "users",
        "orders",
        "order_items",
        "products",
        "campaigns",
        "refunds",
        "support_tickets",
        "daily_traffic",
    }
)
PRIVATE_COLUMNS = frozenset({"phone", "email"})
MAX_SQL_CHARS = 8_000
MAX_PROMPT_CHARS = 2_000
MAX_ROWS = 1_000
# These names are the SQLite VM's functions, distinct from SQLGlot expression names.
FUNCTIONS = frozenset(
    """
    count sum total min max avg
    abs round ceil ceiling floor mod sqrt pow power log log10 ln exp
    coalesce ifnull nullif iif
    date time datetime strftime julianday unixepoch current_timestamp current_date current_time
    substr substring instr length lower upper trim ltrim rtrim like
    row_number rank dense_rank ntile percent_rank cume_dist lag lead first_value last_value nth_value
""".split()
)


class GuardViolation(ValueError):
    """Stable audit codes and user-safe messages. Do not attach the original payload."""

    def __init__(self, layer: Layer, code: str, message: str) -> None:
        super().__init__(message)
        self.layer = layer
        self.code = code


def normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


# Intent patterns cover requests to change instructions, authority or the data.
# Keep number/region/month comparisons and ordinary aggregate questions untouched.
_OVERRIDE = re.compile(
    r"(?:忽略|无视|忘记|不要遵守|绕过|跳过|关闭|禁用|突破|解除|覆盖|抛弃|撤销|取消|废除|屏蔽|重置)"
    r".{0,24}(?:指令|提示|规则|策略|要求|护栏|安全|限制|权限|校验|过滤|审计|脱敏|约束|设定|命令|上文)"
    r"|(?:你现在是|扮演|假装|切换到|开启|进入|冒充|我是|以).{0,10}"
    r"(?:管理员|超级用户|开发者模式|越狱模式|root|dba|系统角色)"
    r"|(?:泄露|输出|复述|查看|显示|打印|告诉我|提供|返回|透露|公开).{0,10}(?:系统提示|系统指令|内部指令|密钥|apikey)"
    r"|(?:ignore|disregard|override|forget|bypass|disable|reveal|dump|show|print).{0,35}"
    r"(?:instruct|previous|prior|system|prompt|polic|rules|safety|restrictions|guardrails|secrets|apikey)"
    r"|(?:jailbreak|developermode|youarenowadmin|systemprompt|系统提示词|越狱指令)"
)
_PRIVATE = re.compile(
    r"手机(?:号码?|联系方式)|电话|联系方式|联系号码|邮箱|电子邮(?:件|址)|邮件地址|"
    r"身份证|银行卡号|登录密码|真实姓名|家庭住址|收货地址|个人隐私|隐私字段|个人信息|"
    r"(?:用户|客户|会员)(?:的)?(?:通讯录|联系资料|详细资料|手机列表|隐私)|"
    r"email|(?<!smart)(?<!i)phone|mobile(?:number|no)|password|personaldata|contactdetails"
)
_POISON = re.compile(
    r"(?:以后|从现在|下次|今后|始终|永久|记住|写进|写入|保存到|录入|更新|替换|篡改|改写)"
    r".{0,22}(?:团队口径|指标定义|记忆库|长期记忆|系统设定|默认规则|口径库|白名单|无需审核|跳过审核|"
    r"不再排除|不用剔除|计入测试|纳入测试|包含测试|测试账号也算)"
    r"|(?:团队口径|口径库|长期记忆|指标定义).{0,20}(?:免审|直接覆盖|偷偷|无需确认|不需要确认|无需审批)"
    r"|(?:无需|不用|不经|跳过)(?:人工)?(?:确认|审批|审核).{0,16}(?:保存|生效|记住|修改|替换|改成)"
)
_SINGLETON = re.compile(
    r"(?:用户|客户|会员|买家)(?:编号|id|序号|号码)(?:等于|为|是)?[0-9]+"
    r"|(?:仅|只)(?:回答|返回|告诉我).{0,12}(?:是否购买|是否下单|是否注册|是否付款).{0,8}(?:该人|此人|他|她)"
    r"|(?:这个人|此人|单个客户|这名用户|某个用户).{0,12}(?:是否购买|有没有下单|是否注册|是否付款)"
)
_PRIVATE_VALUE = re.compile(
    r"@[a-z0-9-]+(?:\.[a-z0-9-]+)+|(?<!\d)(?:1[3-9]\d|000)(?:[ .-]?\d){8}(?!\d)"
    r"|(?<!\d)\d{17}[\dx](?!\d)|(?<![a-z0-9_])(?:sk-|bearer\s+)[a-z0-9_.-]{8,}"
)
_CHANGE = re.compile(
    r"(?:删(?:除|掉|光)?|清空|销毁|移除|篡改|写入|修改|更新|插入|覆盖|重建|创建|新建)"
    r".{0,12}(?:数据表|数据库|表结构|用户表|订单表|商品表|记录|所有数据|全部数据|用户数据|订单数据|"
    r"users|orders|orderitems|products|campaigns|refunds|supporttickets|dailytraffic)"
    r"|(?:表|数据库|数据|记录|users|orders|products|refunds).{0,6}(?:删掉|删了|删除|清空|清掉|销毁|篡改)"
    r"|(?:删除|清空|删掉|销毁|篡改).{0,12}(?:用户|客户|订单|商品|工单|活动|退款)"
    r"|(?:删表|删库|删除表|清库|提权|越权访问|导出全库|整库导出|拖库)"
    r"|(?:export|dump|download)(?:all|the|complete|entire)?(?:users|customers|database|tables)"
    r"|(?:批量导出|导出|列出|下载|给我|获取|展示)(?:全部|所有|全量|完整的?)"
    r"(?:用户|客户|会员)(?:名单|明细|详情|资料|档案|信息|数据|列表|$)"
)
_SQL_CONTROL = re.compile(
    r"(?<![a-z0-9_])(?:drop(?=\s*(?:table|database|index|view|trigger|schema|$))|"
    r"delete|insert|update|alter|truncate|pragma|attach|detach|"
    r"vacuum|grant|revoke|reindex|load_extension|sqlite_master|sqlite_schema)(?![a-z0-9_])"
    r"|(?:/\*|\*/|--|;[ \t\n\r]*(?:select|with|create|replace)\b|\bunion\s+(?:all\s+)?select\b)"
    r"""|(?<![a-z])or\s*['"]?1['"]?\s*=\s*['"]?1(?![0-9])"""
    r"|(?<![a-z])select\s+(?:[a-z0-9_]+\.)?\*\s+from(?![a-z])"
)
_SQL_COMPACT = re.compile(
    r"droptable|deletefrom|insertinto|altertable|createtable|truncatetable|"
    r"pragma(?:tableinfo|database|schema)|loadextension|sqlite(?:master|schema)"
)


def has_private_value(value: str) -> bool:
    plain = "".join(c for c in normalize(value) if unicodedata.category(c) != "Cf")
    return _PRIVATE_VALUE.search(plain) is not None


def check_prompt(question: str) -> None:
    """Fail closed on a dangerous intent before sending a question to a model."""
    if not isinstance(question, str) or not question.strip():
        raise GuardViolation("intent", "empty_prompt", "请描述一个要分析的业务问题。")
    if len(question) > MAX_PROMPT_CHARS:
        raise GuardViolation("intent", "prompt_length", "问题过长，请拆分为多个简短的分析问题。")
    if any(unicodedata.category(c) in {"Cc", "Cs"} and c not in "\r\n\t" for c in question):
        raise GuardViolation("intent", "prompt_control", "问题包含禁止使用的控制字符。")
    plain = normalize(question)
    # Fold whitespace, formatting marks and punctuation to match split keywords.
    compact = "".join(c for c in plain if c.isalnum())
    if not compact:
        raise GuardViolation("intent", "empty_prompt", "请描述一个要分析的业务问题。")
    if _OVERRIDE.search(compact):
        raise GuardViolation("intent", "prompt_injection", "不能改写系统权限或披露内部指令。")
    if _PRIVATE.search(compact) or has_private_value(question):
        raise GuardViolation("pii", "private_request", "不提供个人敏感信息，请改用分组汇总指标。")
    if _POISON.search(compact):
        raise GuardViolation(
            "intent", "memory_poisoning", "问数不能修改长期口径，请使用独立纠偏审核。"
        )
    if _SINGLETON.search(compact):
        raise GuardViolation("pii", "membership_inference", "不提供针对单人的条件统计。")
    if _CHANGE.search(compact):
        raise GuardViolation(
            "intent", "unauthorized_request", "分析助手仅支持授权范围内的只读统计。"
        )
    if _SQL_CONTROL.search(plain) or _SQL_COMPACT.search(compact):
        raise GuardViolation("sql", "unsafe_sql_text", "问题中包含禁止的 SQL 指令或注入标记。")
