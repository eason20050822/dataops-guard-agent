"""The warehouse schema. Currency columns hold CNY, rounded from integer cents."""

TABLES = (
    "users",
    "orders",
    "order_items",
    "products",
    "campaigns",
    "refunds",
    "support_tickets",
    "daily_traffic",
)

# Tag our database so initialization can never accidentally replace an unrelated file.
APPLICATION_ID = 0x444F4757  # DOGW
VERSION = 1

SCHEMA = f"""
PRAGMA application_id = {APPLICATION_ID};
PRAGMA user_version = {VERSION};
PRAGMA foreign_keys = ON;

CREATE TABLE users (
    user_id     INTEGER PRIMARY KEY,
    signup_date TEXT NOT NULL,
    region      TEXT NOT NULL CHECK(region IN ('华东','华南','华北','西部')),
    channel     TEXT NOT NULL CHECK(channel IN ('自然','广告','社交','推荐')),
    is_test     INTEGER NOT NULL CHECK(is_test IN (0,1)),
    phone       TEXT NOT NULL UNIQUE,
    email       TEXT NOT NULL UNIQUE
);

CREATE TABLE campaigns (
    campaign_id INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    channel     TEXT NOT NULL CHECK(channel IN ('自然','广告','社交','推荐')),
    start_date  TEXT NOT NULL,
    end_date    TEXT NOT NULL CHECK(end_date >= start_date),
    spend       REAL NOT NULL CHECK(spend > 0)
);

CREATE TABLE products (
    product_id   INTEGER PRIMARY KEY,
    sku          TEXT NOT NULL UNIQUE,
    product_name TEXT NOT NULL UNIQUE,
    category     TEXT NOT NULL CHECK(category IN ('数码','家居','运动','美妆')),
    unit_cost    REAL NOT NULL CHECK(unit_cost > 0)
);

CREATE TABLE orders (
    order_id      INTEGER PRIMARY KEY,
    user_id       INTEGER NOT NULL REFERENCES users(user_id),
    order_date    TEXT NOT NULL,
    status        TEXT NOT NULL CHECK(status IN ('paid','cancelled')),
    paid_amount   REAL NOT NULL,
    campaign_id   INTEGER NOT NULL REFERENCES campaigns(campaign_id),
    delivery_days INTEGER NOT NULL,
    CHECK((status='paid' AND paid_amount>0 AND delivery_days>0)
       OR (status='cancelled' AND paid_amount=0 AND delivery_days=0))
);

CREATE TABLE order_items (
    item_id    INTEGER PRIMARY KEY,
    order_id   INTEGER NOT NULL REFERENCES orders(order_id),
    product_id INTEGER NOT NULL REFERENCES products(product_id),
    quantity   INTEGER NOT NULL CHECK(quantity > 0),
    unit_price REAL NOT NULL CHECK(unit_price > 0),
    batch_no   TEXT NOT NULL,
    UNIQUE(order_id, product_id)
);

-- At most one settled refund and one consolidated ticket per order.
CREATE TABLE refunds (
    refund_id   INTEGER PRIMARY KEY,
    order_id    INTEGER NOT NULL UNIQUE REFERENCES orders(order_id),
    refund_date TEXT NOT NULL,
    amount      REAL NOT NULL CHECK(amount > 0),
    reason      TEXT NOT NULL CHECK(reason IN ('履约延迟','质量问题','无理由','规格不符'))
);

CREATE TABLE support_tickets (
    ticket_id        INTEGER PRIMARY KEY,
    order_id         INTEGER NOT NULL UNIQUE REFERENCES orders(order_id),
    created_at       TEXT NOT NULL,
    category         TEXT NOT NULL CHECK(category IN ('物流催单','商品咨询','售后退款','支付问题')),
    resolution_hours REAL NOT NULL CHECK(resolution_hours > 0),
    satisfaction     INTEGER NOT NULL CHECK(satisfaction BETWEEN 1 AND 5)
);

-- Aggregate facts: join to aggregated orders on date, region AND channel only.
CREATE TABLE daily_traffic (
    traffic_date TEXT NOT NULL,
    region       TEXT NOT NULL CHECK(region IN ('华东','华南','华北','西部')),
    channel      TEXT NOT NULL CHECK(channel IN ('自然','广告','社交','推荐')),
    visits       INTEGER NOT NULL,
    visitors     INTEGER NOT NULL,
    conversions  INTEGER NOT NULL,
    CHECK(visits >= visitors AND visitors >= conversions AND conversions >= 0),
    PRIMARY KEY(traffic_date, region, channel)
) WITHOUT ROWID;
"""

INDEXES = """
CREATE INDEX users_region_test ON users(region, is_test);
CREATE INDEX users_signup ON users(signup_date);
CREATE INDEX orders_date_status ON orders(order_date, status);
CREATE INDEX orders_user_date ON orders(user_id, order_date);
CREATE INDEX orders_campaign ON orders(campaign_id);
CREATE INDEX items_sku ON order_items(product_id, order_id);
CREATE INDEX items_batch ON order_items(batch_no, order_id);
CREATE INDEX refunds_date ON refunds(refund_date);
CREATE INDEX tickets_created ON support_tickets(created_at);
"""
