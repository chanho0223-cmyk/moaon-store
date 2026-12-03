-- 모아온 단골매장 — SQLite schema (v1: 1~14번 사양)
-- 원칙: 업무 데이터는 모두 store_id 로 격리. 플랫폼 운영자만 예외.
PRAGMA foreign_keys = ON;

-- ───────────────────────────── 플랫폼(운영자) ─────────────────────────────
CREATE TABLE IF NOT EXISTS platform_admins (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS plans (
    code          TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    monthly_fee   INTEGER NOT NULL DEFAULT 0,
    billing_months INTEGER NOT NULL DEFAULT 1,
    max_customers INTEGER,
    max_staff     INTEGER,
    ai_limit      INTEGER NOT NULL DEFAULT 30,
    sms_included  INTEGER NOT NULL DEFAULT 0,
    features      TEXT NOT NULL DEFAULT '[]',
    is_active     INTEGER NOT NULL DEFAULT 1,
    sort_order    INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 매장(테넌트) ─────────────────────────────
CREATE TABLE IF NOT EXISTS stores (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    slug               TEXT NOT NULL UNIQUE,
    name               TEXT NOT NULL,
    category           TEXT,
    tagline            TEXT,
    logo_path          TEXT,
    brand_color        TEXT NOT NULL DEFAULT '#2563eb',
    phone              TEXT,
    address            TEXT,
    description        TEXT,
    business_hours     TEXT NOT NULL DEFAULT '{}',
    status             TEXT NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending','active','suspended','terminated')),
    status_reason      TEXT,
    business_no        TEXT,
    business_name      TEXT,
    owner_name         TEXT,
    business_verified_at TEXT,
    -- 포인트
    points_enabled     INTEGER NOT NULL DEFAULT 1,
    point_rate         REAL NOT NULL DEFAULT 0.01,
    point_expiry_days  INTEGER NOT NULL DEFAULT 365,
    point_min_amount   INTEGER NOT NULL DEFAULT 0,
    -- 문자 발송
    sms_mode           TEXT NOT NULL DEFAULT 'phone_plan'
                       CHECK (sms_mode IN ('phone_plan','api')),
    sms_sender         TEXT,
    sms_daily_limit    INTEGER NOT NULL DEFAULT 50,
    sms_same_number_days INTEGER NOT NULL DEFAULT 7,
    sms_paused     INTEGER NOT NULL DEFAULT 0,
    sms_carrier        TEXT,
    sms_plan_name      TEXT,
    sms_sim_slot       INTEGER NOT NULL DEFAULT 0,
    sms_plan_checked_at TEXT,
    sms_balance        INTEGER NOT NULL DEFAULT 0,
    api_provider       TEXT NOT NULL DEFAULT 'none',
    api_sender_status  TEXT NOT NULL DEFAULT 'none',   -- none/pending/registered/rejected
    api_test_mode      INTEGER NOT NULL DEFAULT 1,
    api_balance        INTEGER NOT NULL DEFAULT 0,
    -- AI 홍보
    ai_monthly_limit   INTEGER NOT NULL DEFAULT 30,
    -- 주문/예약
    order_enabled      INTEGER NOT NULL DEFAULT 1,
    reservation_enabled INTEGER NOT NULL DEFAULT 1,
    pickup_slots       TEXT NOT NULL DEFAULT '[]',
    -- 통화 후 안내
    call_after_enabled INTEGER NOT NULL DEFAULT 0,
    call_after_settings TEXT NOT NULL DEFAULT '{}',
    qr_token           TEXT UNIQUE,
    plan_code          TEXT NOT NULL DEFAULT 'basic' REFERENCES plans(code),
    subscription_status TEXT NOT NULL DEFAULT 'trial'
                       CHECK (subscription_status IN ('trial','active','past_due','canceled')),
    trial_ends_at      TEXT,
    next_billing_at    TEXT,
    created_at         TEXT NOT NULL DEFAULT (datetime('now')),
    approved_at        TEXT,
    approved_by        INTEGER REFERENCES platform_admins(id),
    suspended_at       TEXT,
    terminated_at      TEXT
);

CREATE TABLE IF NOT EXISTS store_users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id      INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    phone         TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('owner','manager','staff')),
    permissions   TEXT NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
    created_by    INTEGER REFERENCES store_users(id),
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    last_login_at TEXT,
    UNIQUE (store_id, phone)
);

CREATE TABLE IF NOT EXISTS devices (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id     INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    model        TEXT,
    token_hash   TEXT NOT NULL UNIQUE,
    last_seen_at TEXT,
    revoked_at   TEXT,
    created_by   INTEGER REFERENCES store_users(id),
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 인증번호 ─────────────────────────────
CREATE TABLE IF NOT EXISTS otp_codes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    phone       TEXT NOT NULL,
    purpose     TEXT NOT NULL CHECK (purpose IN ('signup','points')),
    store_id    INTEGER REFERENCES stores(id) ON DELETE CASCADE,
    code_hash   TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    consumed_at TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    ip          TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 상품 ─────────────────────────────
CREATE TABLE IF NOT EXISTS products (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    price       INTEGER NOT NULL DEFAULT 0,
    description TEXT,
    image_path  TEXT,
    options     TEXT NOT NULL DEFAULT '[]',       -- [{name, choices:[{label, price}]}]
    stock       INTEGER NOT NULL DEFAULT 0,
    sold_out    INTEGER NOT NULL DEFAULT 0,
    sale_from   TEXT,
    sale_to     TEXT,
    is_active   INTEGER NOT NULL DEFAULT 1,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 고객 ─────────────────────────────
CREATE TABLE IF NOT EXISTS customers (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id            INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    name                TEXT NOT NULL,
    phone               TEXT NOT NULL,
    memo                TEXT,
    tags                TEXT NOT NULL DEFAULT '[]',
    marketing_consent   INTEGER NOT NULL DEFAULT 0,
    consent_at          TEXT,
    consent_path        TEXT,
    interest_product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    first_visit_at      TEXT,
    last_visit_at       TEXT,
    visit_count         INTEGER NOT NULL DEFAULT 0,
    total_spend         INTEGER NOT NULL DEFAULT 0,
    point_balance       INTEGER NOT NULL DEFAULT 0,
    birth_md            TEXT,                       -- MM-DD (생일 쿠폰용, 선택)
    source              TEXT NOT NULL DEFAULT 'direct',
    created_by          INTEGER REFERENCES store_users(id),
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
    deleted_at          TEXT,
    UNIQUE (store_id, phone)
);

CREATE TABLE IF NOT EXISTS customer_consents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL DEFAULT 'marketing',
    agreed      INTEGER NOT NULL,
    path        TEXT NOT NULL,
    ip          TEXT,
    created_by  INTEGER REFERENCES store_users(id),
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 수신거부 명단(번호 단위, 고객 삭제와 무관하게 유지)
CREATE TABLE IF NOT EXISTS sms_optouts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id   INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    phone      TEXT NOT NULL,
    reason     TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (store_id, phone)
);

CREATE TABLE IF NOT EXISTS purchases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id      INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    customer_id   INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    product_id    INTEGER REFERENCES products(id) ON DELETE SET NULL,
    product_name  TEXT,
    amount        INTEGER NOT NULL DEFAULT 0,
    quantity      INTEGER NOT NULL DEFAULT 1,
    points_earned INTEGER NOT NULL DEFAULT 0,
    points_used   INTEGER NOT NULL DEFAULT 0,
    visited_at    TEXT NOT NULL,
    note          TEXT,
    status        TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed','refunded')),
    refunded_at   TEXT,
    refunded_by   INTEGER REFERENCES store_users(id),
    created_by    INTEGER REFERENCES store_users(id),
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS point_transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id      INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    customer_id   INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    delta         INTEGER NOT NULL,
    balance_after INTEGER NOT NULL,
    reason        TEXT,
    kind          TEXT NOT NULL DEFAULT 'adjust',   -- purchase/use/refund/adjust/expire/cancel
    ref_type      TEXT,
    ref_id        INTEGER,
    created_by    INTEGER REFERENCES store_users(id),
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 적립 포인트 로트(만료·FIFO 사용 계산)
CREATE TABLE IF NOT EXISTS point_lots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    earned      INTEGER NOT NULL,
    remaining   INTEGER NOT NULL,
    expires_at  TEXT,
    kind        TEXT NOT NULL DEFAULT 'purchase',
    ref_type    TEXT,
    ref_id      INTEGER,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 쿠폰 ─────────────────────────────
CREATE TABLE IF NOT EXISTS coupons (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id       INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    description    TEXT,
    discount_type  TEXT NOT NULL DEFAULT 'amount',   -- amount/percent
    discount_value INTEGER NOT NULL DEFAULT 0,
    min_amount     INTEGER NOT NULL DEFAULT 0,
    valid_from     TEXT,
    valid_until    TEXT,
    issue_limit    INTEGER NOT NULL DEFAULT 0,       -- 0=무제한
    auto_issue     TEXT NOT NULL DEFAULT 'none',     -- none/signup/birthday/inactive
    inactive_days  INTEGER NOT NULL DEFAULT 60,
    is_active      INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS coupon_issues (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id     INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    coupon_id    INTEGER NOT NULL REFERENCES coupons(id) ON DELETE CASCADE,
    customer_id  INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    code         TEXT NOT NULL UNIQUE,
    status       TEXT NOT NULL DEFAULT 'issued'
                 CHECK (status IN ('issued','used','expired','canceled')),
    issued_at    TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at   TEXT,
    used_at      TEXT,
    used_order_id INTEGER,
    canceled_at  TEXT
);

-- ───────────────────────────── 주문·예약 ─────────────────────────────
CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id        INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    customer_id     INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    order_no        TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'received'
                    CHECK (status IN ('received','accepted','ready','done','canceled')),
    payment_status  TEXT NOT NULL DEFAULT 'unpaid'
                    CHECK (payment_status IN ('unpaid','paid','refunded','canceled')),
    payment_method  TEXT NOT NULL DEFAULT 'on_site',   -- on_site/test_card (PG 준비)
    total_amount    INTEGER NOT NULL DEFAULT 0,
    points_used     INTEGER NOT NULL DEFAULT 0,
    points_earned   INTEGER NOT NULL DEFAULT 0,
    coupon_discount INTEGER NOT NULL DEFAULT 0,
    coupon_issue_id INTEGER REFERENCES coupon_issues(id) ON DELETE SET NULL,
    pickup_date     TEXT,
    pickup_slot     TEXT,
    customer_name   TEXT,
    customer_phone  TEXT,
    note            TEXT,
    stock_restored  INTEGER NOT NULL DEFAULT 0,
    canceled_reason TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (store_id, order_no)
);

CREATE TABLE IF NOT EXISTS order_items (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    store_id     INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    product_id   INTEGER REFERENCES products(id) ON DELETE SET NULL,
    product_name TEXT NOT NULL,
    unit_price   INTEGER NOT NULL,
    qty          INTEGER NOT NULL DEFAULT 1,
    options      TEXT NOT NULL DEFAULT '[]',
    options_price INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS reservations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    res_no      TEXT,
    reserved_at TEXT NOT NULL,
    party_size  INTEGER NOT NULL DEFAULT 1,
    name        TEXT,
    phone       TEXT,
    status      TEXT NOT NULL DEFAULT 'requested'
                CHECK (status IN ('requested','confirmed','done','canceled')),
    note        TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 문자 발송 ─────────────────────────────
CREATE TABLE IF NOT EXISTS sms_campaigns (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id        INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    title           TEXT,
    body            TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'promo',        -- promo/after_call/manual
    mode            TEXT NOT NULL DEFAULT 'phone_plan',  -- phone_plan/api
    segment         TEXT NOT NULL DEFAULT 'consent',
    status          TEXT NOT NULL DEFAULT 'prepared',    -- prepared/sending/done/canceled
    recipient_count INTEGER NOT NULL DEFAULT 0,
    excluded_count  INTEGER NOT NULL DEFAULT 0,
    sent_count      INTEGER NOT NULL DEFAULT 0,
    failed_count    INTEGER NOT NULL DEFAULT 0,
    estimated_cost  INTEGER NOT NULL DEFAULT 0,
    scheduled_at    TEXT,
    sent_by         INTEGER REFERENCES store_users(id),
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at     TEXT
);

CREATE TABLE IF NOT EXISTS sms_messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id         INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    campaign_id      INTEGER REFERENCES sms_campaigns(id) ON DELETE SET NULL,
    customer_id      INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    to_phone         TEXT NOT NULL,
    body             TEXT NOT NULL,
    kind             TEXT NOT NULL DEFAULT 'promo',
    mode             TEXT NOT NULL DEFAULT 'phone_plan',
    status           TEXT NOT NULL DEFAULT 'prepared',
                     -- prepared/composer_opened/sent/failed/blocked/simulated
    provider         TEXT,
    provider_msg_id  TEXT,
    error            TEXT,
    cost             INTEGER NOT NULL DEFAULT 0,
    sent_by          INTEGER REFERENCES store_users(id),
    sent_at          TEXT,
    created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sms_schedules (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id     INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    payload      TEXT NOT NULL,           -- {body, kind, segment, customer_ids, mode}
    scheduled_at TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'scheduled',  -- scheduled/sent/canceled/failed
    result       TEXT NOT NULL DEFAULT '{}',
    created_by   INTEGER REFERENCES store_users(id),
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    processed_at TEXT
);

CREATE TABLE IF NOT EXISTS sms_templates (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    title    TEXT NOT NULL,
    body     TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 통화 후 안내 ─────────────────────────────
CREATE TABLE IF NOT EXISTS call_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id       INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    customer_id    INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    phone          TEXT NOT NULL,
    direction      TEXT NOT NULL DEFAULT 'outgoing',  -- incoming/outgoing/missed
    duration_sec   INTEGER NOT NULL DEFAULT 0,
    occurred_at    TEXT NOT NULL,
    source         TEXT NOT NULL DEFAULT 'device',    -- device/test/manual
    dedupe_key     TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'received',
                   -- received/sent/skipped/blocked/failed
    blocked_reason TEXT,
    sms_message_id INTEGER REFERENCES sms_messages(id) ON DELETE SET NULL,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (store_id, dedupe_key)
);

-- ───────────────────────────── AI 홍보자료 ─────────────────────────────
CREATE TABLE IF NOT EXISTS promo_drafts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    title       TEXT,
    inputs      TEXT NOT NULL DEFAULT '{}',
    outputs     TEXT NOT NULL DEFAULT '{}',
    image_path  TEXT,
    generator   TEXT NOT NULL DEFAULT 'rule_based',
    status      TEXT NOT NULL DEFAULT 'draft',   -- draft/approved/sent/discarded
    created_by  INTEGER REFERENCES store_users(id),
    approved_by INTEGER REFERENCES store_users(id),
    approved_at TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ai_usage (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id   INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    user_id    INTEGER REFERENCES store_users(id),
    kind       TEXT NOT NULL DEFAULT 'promo',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 성과 추적 ─────────────────────────────
CREATE TABLE IF NOT EXISTS tracked_links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    code        TEXT NOT NULL UNIQUE,
    label       TEXT,
    target_path TEXT NOT NULL DEFAULT '/',
    clicks      INTEGER NOT NULL DEFAULT 0,
    created_by  INTEGER REFERENCES store_users(id),
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS link_clicks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id   INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    link_id    INTEGER NOT NULL REFERENCES tracked_links(id) ON DELETE CASCADE,
    ip         TEXT,
    ua         TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 구독 청구(테스트) ─────────────────────────────
CREATE TABLE IF NOT EXISTS subscription_invoices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    period_start TEXT NOT NULL,
    period_end   TEXT NOT NULL,
    amount       INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'test_paid',  -- test_paid/unpaid/refunded
    paid_at      TEXT,
    memo         TEXT,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 감사 로그 ─────────────────────────────
CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    INTEGER REFERENCES stores(id) ON DELETE SET NULL,
    actor_type  TEXT NOT NULL,
    actor_id    INTEGER,
    actor_name  TEXT,
    action      TEXT NOT NULL,
    target_type TEXT,
    target_id   INTEGER,
    detail      TEXT NOT NULL DEFAULT '{}',
    ip          TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS import_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id   INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    user_id    INTEGER REFERENCES store_users(id),
    filename   TEXT,
    source     TEXT NOT NULL DEFAULT 'csv',
    total      INTEGER NOT NULL DEFAULT 0,
    created    INTEGER NOT NULL DEFAULT 0,
    skipped    INTEGER NOT NULL DEFAULT 0,
    failed     INTEGER NOT NULL DEFAULT 0,
    errors     TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────────── 인덱스 ─────────────────────────────
CREATE INDEX IF NOT EXISTS idx_customers_store       ON customers(store_id, deleted_at);
CREATE INDEX IF NOT EXISTS idx_customers_store_phone ON customers(store_id, phone);
CREATE INDEX IF NOT EXISTS idx_customers_last_visit  ON customers(store_id, last_visit_at);
CREATE INDEX IF NOT EXISTS idx_purchases_customer    ON purchases(store_id, customer_id, visited_at);
CREATE INDEX IF NOT EXISTS idx_points_customer       ON point_transactions(store_id, customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_lots_customer         ON point_lots(store_id, customer_id, expires_at);
CREATE INDEX IF NOT EXISTS idx_sms_store             ON sms_messages(store_id, created_at);
CREATE INDEX IF NOT EXISTS idx_sms_phone             ON sms_messages(store_id, to_phone, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_store           ON audit_logs(store_id, created_at);
CREATE INDEX IF NOT EXISTS idx_consents_customer     ON customer_consents(store_id, customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_otp_phone             ON otp_codes(phone, purpose, created_at);
CREATE INDEX IF NOT EXISTS idx_store_users_phone     ON store_users(phone);
CREATE INDEX IF NOT EXISTS idx_orders_store          ON orders(store_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_coupon_issues_store   ON coupon_issues(store_id, customer_id, status);
CREATE INDEX IF NOT EXISTS idx_call_events_store     ON call_events(store_id, created_at);
CREATE INDEX IF NOT EXISTS idx_devices_store         ON devices(store_id, revoked_at);
