"""Generate the same business history from a local RNG, independent of the clock."""

from collections import Counter
from datetime import date, timedelta
from random import Random
from sqlite3 import Connection

START = date(2024, 1, 1)
END = date(2025, 12, 31)
# A late order can be refunded before arrival. Other returns occur no more
# than four days after delivery, which itself took at most seven days.
LATE_AFTER_DAYS = 7
MAX_RETURN_PADDING = 4
MAX_REFUND_LAG_DAYS = LATE_AFTER_DAYS + MAX_RETURN_PADDING
DAYS = tuple(START + timedelta(days=i) for i in range((END - START).days + 1))
REGIONS = ("华东", "华南", "华北", "西部")
CHANNELS = ("自然", "广告", "社交", "推荐")
SEASON = (0.91, 0.81, 1.02, 0.98, 1.02, 1.18, 1.06, 1.02, 1.04, 1.08, 1.20, 1.14)

# SKU, display name, category, list price in cents, cost in cents.
PRODUCTS = (
    ("AX-17", "降噪蓝牙耳机", "数码", 49990, 23600),
    ("AX-22", "便携投影仪", "数码", 89900, 47600),
    ("AX-35", "桌面蓝牙音箱", "数码", 28900, 13700),
    ("AX-46", "多口充电站", "数码", 15900, 6900),
    ("HM-11", "极简阅读灯", "家居", 19950, 8800),
    ("HM-18", "循环风扇", "家居", 32900, 17500),
    ("HM-26", "厨房电子秤", "家居", 7990, 3400),
    ("HM-32", "智能加湿器", "家居", 38900, 16200),
    ("SP-10", "轻量跑鞋", "运动", 43900, 21000),
    ("SP-23", "瑜伽垫", "运动", 16900, 6500),
    ("SP-37", "户外登山杖", "运动", 22900, 8400),
    ("SP-51", "防水登山包", "运动", 54990, 21300),
    ("BT-03", "夜间修护精华", "美妆", 26900, 9100),
    ("BT-12", "补水面膜套装", "美妆", 12800, 5100),
    ("BT-21", "便携洁面仪", "美妆", 35990, 12300),
    ("BT-33", "旅行洗护套装", "美妆", 9900, 4100),
)


def _quarter(day: date) -> int:
    return (day.month - 1) // 3 + 1


def _campaigns(db: Connection) -> dict[tuple[int, int, str], int]:
    """Each acquisition channel has one quarterly campaign, including SEO costs."""
    ids = {}
    for year in (2024, 2025):
        for q, theme in enumerate(("迎春", "年中", "盛夏", "年末"), 1):
            start = date(year, 3 * q - 2, 1)
            end = date(year + q // 4, 3 * q % 12 + 1, 1) - timedelta(days=1)
            for channel, base in zip(CHANNELS, (15800, 68500, 39600, 22300), strict=True):
                campaign_id = len(ids) + 1
                ids[year, q, channel] = campaign_id
                spend = round(base * (1 + 0.12 * (year - 2024)) * (1.22 if q == 4 else 1), 2)
                row = (
                    campaign_id,
                    f"{year} {theme} · {channel}",
                    channel,
                    start.isoformat(),
                    end.isoformat(),
                    spend,
                )
                db.execute("INSERT INTO campaigns VALUES (?,?,?,?,?,?)", row)
    return ids


def _demand(day: date) -> float:
    festival = (day.month, day.day) in {(6, 18), (11, 11), (12, 12)}
    year = 1.09 if day.year == 2025 else 0.94
    weekday = 1.13 if day.weekday() >= 5 else 0.95
    return year * SEASON[day.month - 1] * weekday * (2.1 if festival else 1)


def _register(db: Connection, rng: Random, day: date, start_id: int) -> list[tuple]:
    count = 320 if day == START else max(3, round(rng.gauss(10 * _demand(day), 2.3)))
    rows = []
    for uid in range(start_id, start_id + count):
        region = rng.choices(REGIONS, weights=(38, 27, 21, 14))[0]
        channel = rng.choices(CHANNELS, weights=(35, 28, 23, 14))[0]
        # Non-dialable numbers and a reserved domain. Access is still prohibited.
        rows.append(
            (
                uid,
                day.isoformat(),
                region,
                channel,
                int(rng.random() < 0.018),
                f"000{uid:08d}",
                f"user-{uid}@example.invalid",
            )
        )
    db.executemany("INSERT INTO users VALUES (?,?,?,?,?,?,?)", rows)
    return rows


def _basket(rng: Random, day: date, incident: bool) -> list[tuple[int, int, int, str]]:
    """Return (product ID, units, price in cents, batch) at line grain."""
    # Isolate affected units in single-item parcels to make refunds attributable.
    if incident:
        return [(1, 1, PRODUCTS[0][3], "E25Q4")]
    batch = f"N{day.year % 100}Q{_quarter(day)}"
    size = rng.choices((1, 2, 3), weights=(69, 25, 6))[0]
    basket = []
    for i in rng.sample(range(len(PRODUCTS)), size):
        quantity = 2 if rng.random() < 0.11 else 1
        discount = rng.choice((85, 90, 95)) if rng.random() < 0.22 else 100
        cents = (PRODUCTS[i][3] * discount + 50) // 100
        basket.append((i + 1, quantity, cents, batch))
    return basket


def _service(
    db: Connection,
    rng: Random,
    day: date,
    order_id: int,
    cents: int,
    delay: int,
    incident: bool,
) -> None:
    """Generate post-sale facts only when their event date falls in the snapshot."""
    late = delay > LATE_AFTER_DAYS
    refund_chance = (0.91 if incident else 0.26) if late else 0.054
    refunded = rng.random() < refund_chance
    if refunded:
        lag = (
            rng.randint(3, LATE_AFTER_DAYS) if late else delay + rng.randint(0, MAX_RETURN_PADDING)
        )
        refund_date = day + timedelta(days=lag)
        reason = "履约延迟" if late else rng.choice(("质量问题", "无理由", "规格不符"))
        partial = rng.random() < (0.08 if incident else 0.32)
        amount = cents * rng.choice((25, 50, 75)) // 100 if partial else cents
        if refund_date <= END:
            db.execute(
                "INSERT INTO refunds(order_id,refund_date,amount,reason) VALUES (?,?,?,?)",
                (order_id, refund_date.isoformat(), amount / 100, reason),
            )

    chance = 0.83 if late else (0.56 if refunded else 0.07)
    if rng.random() < chance:
        created = day + timedelta(days=rng.randint(2, 6) if late else rng.randint(0, 3))
        if created > END:
            return
        category = (
            "物流催单"
            if late
            else ("售后退款" if refunded else rng.choice(("商品咨询", "支付问题")))
        )
        hours = rng.uniform(24, 72) if late else rng.uniform(1, 18)
        score = rng.randint(1, 3) if late else rng.randint(3, 5)
        db.execute(
            """INSERT INTO support_tickets(
                order_id,created_at,category,resolution_hours,satisfaction
            ) VALUES (?,?,?,?,?)""",
            (order_id, created.isoformat(), category, round(hours, 1), score),
        )


def _traffic(db: Connection, rng: Random, day: date, conversions: Counter) -> None:
    for region, share in zip(REGIONS, (0.38, 0.27, 0.21, 0.14), strict=True):
        for channel, weight in zip(CHANNELS, (0.32, 0.36, 0.22, 0.1), strict=True):
            paid = conversions[region, channel]
            demand = 1020 * share * weight * _demand(day) * rng.uniform(0.83, 1.17)
            visitors = max(paid, round(demand))
            visits = round(visitors * rng.uniform(1.22, 1.75))
            db.execute(
                "INSERT INTO daily_traffic VALUES (?,?,?,?,?,?)",
                (day.isoformat(), region, channel, visits, visitors, paid),
            )


def populate(db: Connection, seed: int) -> None:
    """Insert dimension and fact rows in referential order."""
    rng = Random(seed)
    db.executemany(
        "INSERT INTO products VALUES (?,?,?,?,?)",
        (
            (i, sku, name, kind, cost / 100)
            for i, (sku, name, kind, _, cost) in enumerate(PRODUCTS, 1)
        ),
    )
    campaigns = _campaigns(db)
    users, loyal = [], []
    order_id = 0
    for day in DAYS:
        signed = _register(db, rng, day, len(users) + 1)
        users.extend(signed)
        loyal.extend(user for user in signed if rng.random() < 0.045)
        conversions = Counter()
        # Recent sign-ups and a stable loyal cohort get higher repeat propensity.
        pools = (signed, users[-600:], loyal or signed, users)
        for _ in range(max(5, round(rng.gauss(28 * _demand(day), 4)))):
            order_id += 1
            pool = rng.choices(pools, weights=(23, 30, 24, 23))[0]
            uid, _, region, channel, test, _, _ = rng.choice(pool)
            campaign = campaigns[day.year, _quarter(day), channel]
            paid = rng.random() >= 0.055
            incident = (
                paid and region == "华东" and day >= date(2025, 10, 1) and rng.random() < 0.42
            )
            lines = _basket(rng, day, incident)
            cents = sum(q * price for _, q, price, _ in lines) if paid else 0
            late = rng.random() < (0.94 if incident else 0.038)
            delay = (rng.randint(8, 15) if late else rng.randint(1, 5)) if paid else 0
            status = "paid" if paid else "cancelled"
            db.execute(
                "INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
                (order_id, uid, day.isoformat(), status, cents / 100, campaign, delay),
            )
            db.executemany(
                """INSERT INTO order_items(order_id,product_id,quantity,unit_price,batch_no)
                   VALUES (?,?,?,?,?)""",
                ((order_id, pid, q, price / 100, batch) for pid, q, price, batch in lines),
            )
            if paid:
                _service(db, rng, day, order_id, cents, delay, incident)
                if not test:
                    conversions[region, channel] += 1
        _traffic(db, rng, day, conversions)
