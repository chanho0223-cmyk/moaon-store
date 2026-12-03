"""데모 데이터 — 정육점과 반찬가게 두 매장을 완전 분리해 넣는다.

- 정담한우 정육점 (청주) / 소담 반찬가게 (안산)
- 두 매장은 고객·주문·포인트·문자 데이터가 서로 보이지 않는다.
"""
import json
import secrets
from datetime import timedelta

from werkzeug.security import generate_password_hash

from .auth import PERMISSIONS
from .db import execute, get_db, query
from .utils import now_kst, normalize_phone, parse_hours, utc_iso

DEMO_PASSWORD = "moaon1234"
ADMIN_EMAIL = "admin@moaon.kr"
ADMIN_PASSWORD = "Moaon!2026"

PLANS = [
    ("free", "무료형", 0, 30, 1, 10, 0, ["고객 관리", "QR 가입", "포인트 기본"], 0, 1),
    ("basic", "기본형", 29000, 300, 3, 50, 1000, ["고객 관리", "문자 발송", "쿠폰", "성과 분석"], 1, 1),
    ("order", "주문예약형", 59000, 2000, 10, 200, 5000,
     ["기본형 전체", "주문·픽업", "예약", "AI 홍보자료", "통화 후 안내"], 2, 1),
]


def _ensure_plans():
    for code, name, fee, max_c, max_s, ai, sms, features, order, months in PLANS:
        if not query("SELECT 1 FROM plans WHERE code=?", (code,), one=True):
            execute("""INSERT INTO plans (code, name, monthly_fee, billing_months, max_customers, max_staff,
                       ai_limit, sms_included, features, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (code, name, fee, months, max_c, max_s, ai, sms,
                     json.dumps(features, ensure_ascii=False), order))


def seed_demo_if_empty():
    if query("SELECT 1 FROM stores LIMIT 1", one=True):
        return False
    seed_demo()
    return True


def seed_demo():
    _ensure_plans()
    if not query("SELECT 1 FROM platform_admins WHERE lower(email)=?", (ADMIN_EMAIL,), one=True):
        execute("""INSERT INTO platform_admins (email, name, password_hash) VALUES (?,?,?)""",
                (ADMIN_EMAIL, "모아온 운영자", generate_password_hash(ADMIN_PASSWORD)))

    store1 = _create_store(
        slug="jeongdam-hanwoo", name="정담한우 정육점", category="정육점",
        tagline="오늘 도축한 한우만 올립니다", color="#9f1239",
        phone="043-000-1004", address="충북 청주시 흥덕구 데모로 12",
        description="한우 등심·불고기·국거리와 양념 불고기를 매일 준비합니다. 픽업 주문을 받습니다.",
        owner_name="박정담", owner_phone="010-1111-2222", business_no="123-45-67890",
        plan="order", sms_mode="phone_plan")
    store2 = _create_store(
        slug="sodam-banchan", name="소담 반찬가게", category="반찬가게",
        tagline="매일 아침 만드는 집반찬", color="#166534",
        phone="031-000-2002", address="경기 안산시 단원구 데모길 8",
        description="오이무침·잡채·김치찌개·제육볶음을 소분해 판매합니다.",
        owner_name="이소담", owner_phone="010-7777-8888", business_no="220-81-12345",
        plan="basic", sms_mode="api")

    p1 = _seed_store1(store1)
    p2 = _seed_store2(store2)

    execute("""INSERT INTO subscription_invoices (store_id, period_start, period_end, amount, status, paid_at, memo)
               VALUES (?,?,?,?,?,datetime('now'),?)""",
            (store1["id"], "2026-11-01", "2026-11-30", 59000, "test_paid", "데모 청구(실결제 아님)"))
    execute("""INSERT INTO subscription_invoices (store_id, period_start, period_end, amount, status, paid_at, memo)
               VALUES (?,?,?,?,?,datetime('now'),?)""",
            (store2["id"], "2026-11-01", "2026-11-30", 29000, "test_paid", "데모 청구(실결제 아님)"))
    return {"store1": store1["name"], "store2": store2["name"], "products": p1 + p2}


def _create_store(*, slug, name, category, tagline, color, phone, address, description,
                  owner_name, owner_phone, business_no, plan, sms_mode="phone_plan"):
    hours = json.dumps(parse_hours({}), ensure_ascii=False)
    trial_end = utc_iso(now_kst() + timedelta(days=14))
    store_id = execute(
        """INSERT INTO stores (slug, name, category, tagline, brand_color, phone, address, description,
           business_hours, status, business_no, business_name, owner_name, business_verified_at,
           qr_token, plan_code, subscription_status, trial_ends_at, next_billing_at,
           sms_mode, sms_sender, sms_carrier, sms_plan_name, sms_sim_slot, sms_plan_checked_at,
           api_provider, api_sender_status, api_balance, order_enabled, reservation_enabled,
           pickup_slots, call_after_enabled, call_after_settings, ai_monthly_limit)
           VALUES (?,?,?,?,?,?,?,?,?,'active',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (slug, name, category, tagline, color, phone, address, description, hours,
         business_no, name, owner_name, utc_iso(), secrets.token_urlsafe(12), plan,
         "trial", trial_end, trial_end,
         sms_mode, phone, "KT", "데모 요금제", 0, "2026-11-30",
         "aligo", "registered", 100000, 1, 1,
         json.dumps([{"label": "11:00~12:00", "capacity": 5},
                     {"label": "14:00~15:00", "capacity": 5},
                     {"label": "17:00~18:00", "capacity": 8}], ensure_ascii=False),
         1, json.dumps({
             "directions": ["incoming", "outgoing"], "min_duration": 10, "delay_seconds": 30,
             "same_number_hours": 24, "daily_limit": 20, "business_hours_only": True,
             "exclude_phones": [], "include_order_link": True,
             "message": "{store}입니다. 통화 감사합니다. 주문·예약은 매장으로 문의해 주세요."
         }, ensure_ascii=False), 100))
    owner_id = execute(
        """INSERT INTO store_users (store_id, name, phone, password_hash, role, permissions)
           VALUES (?,?,?,?,?,?)""",
        (store_id, owner_name, normalize_phone(owner_phone), generate_password_hash(DEMO_PASSWORD), "owner",
         json.dumps(list(PERMISSIONS.keys()))))
    return {"id": store_id, "slug": slug, "name": name, "owner_id": owner_id, "owner_name": owner_name}


def _product(store_id, name, price, description, stock, sort, options=None, image=None):
    return execute(
        """INSERT INTO products (store_id, name, price, description, image_path, options, stock, sort_order)
           VALUES (?,?,?,?,?,?,?,?)""",
        (store_id, name, price, description, image, json.dumps(options or [], ensure_ascii=False),
         stock, sort))


def _customer(store_id, name, phone, *, days_ago=30, last_visit_days=7, visits=2, spend=0,
              points_balance=0, consent=True, tags=None, memo="", source="direct",
              interest=None, birth_md=None):
    cid = execute(
        """INSERT INTO customers (store_id, name, phone, memo, tags, marketing_consent, consent_at,
           consent_path, interest_product_id, first_visit_at, last_visit_at, visit_count, total_spend,
           point_balance, birth_md, source)
           VALUES (?,?,?,?,?,?,datetime('now', ?),?,?,datetime('now', ?),datetime('now', ?),?,?,?,?,?)""",
        (store_id, name, normalize_phone(phone), memo, json.dumps(tags or [], ensure_ascii=False),
         1 if consent else 0, f"-{days_ago} days", "데모 등록", interest,
         f"-{max(days_ago, last_visit_days)} days", f"-{last_visit_days} days",
         visits, spend, points_balance, birth_md, source))
    execute("UPDATE customers SET created_at=datetime('now', ?) WHERE id=?", (f"-{days_ago} days", cid))
    if points_balance:
        execute("""INSERT INTO point_lots (store_id, customer_id, earned, remaining, expires_at, kind)
                   VALUES (?,?,?,?,datetime('now','+1 year'),'purchase')""",
                (store_id, cid, points_balance, points_balance))
        execute("""INSERT INTO point_transactions (store_id, customer_id, delta, balance_after, reason, kind)
                   VALUES (?,?,?,?,?, 'purchase')""",
                (store_id, cid, points_balance, points_balance, "데모 구매 적립"))
    return cid


def _seed_store1(store):
    sid = store["id"]
    products = [
        _product(sid, "한우 등심 1kg", 45000, "1++ 등심, 당일 손질", 10, 0,
                 [{"name": "두께", "choices": [{"label": "얇게", "price": 0}, {"label": "도톰하게", "price": 0}]}]),
        _product(sid, "한우 불고기 500g", 18000, "불고기용 1++", 20, 1,
                 [{"name": "양념", "choices": [{"label": "생고기", "price": 0}, {"label": "양념", "price": 2000}]}]),
        _product(sid, "한우 국거리 500g", 15000, "국거리용", 15, 2),
        _product(sid, "양념 불고기 1kg", 22000, "매장 비법 양념", 8, 3),
    ]
    execute("""INSERT INTO store_users (store_id, name, phone, password_hash, role, permissions, created_by)
               VALUES (?,?,?,?,?,?,?)""",
            (sid, "김매니저", normalize_phone("010-3333-4444"), generate_password_hash(DEMO_PASSWORD), "manager",
             json.dumps(["customers.view", "customers.edit", "sms.send", "points.adjust", "orders.manage",
                         "settings.manage", "analytics.view", "audit.view"]), store["owner_id"]))
    execute("""INSERT INTO store_users (store_id, name, phone, password_hash, role, permissions, created_by)
               VALUES (?,?,?,?,?,?,?)""",
            (sid, "이알바", normalize_phone("010-5555-6666"), generate_password_hash(DEMO_PASSWORD), "staff",
             json.dumps(["customers.view"]), store["owner_id"]))
    customers = [
        _customer(sid, "김철수", "010-9000-0001", days_ago=200, last_visit_days=2, visits=12, spend=540000,
                  points_balance=5400, tags=["단골", "등심"], memo="등심 도톰하게 선호", interest=products[0]),
        _customer(sid, "이영희", "010-9000-0002", days_ago=150, last_visit_days=5, visits=7, spend=310000,
                  points_balance=3100, tags=["단골", "불고기"], interest=products[1]),
        _customer(sid, "박민수", "010-9000-0003", days_ago=90, last_visit_days=75, visits=3, spend=120000,
                  points_balance=1200, tags=["국거리"], memo="국거리 위주", interest=products[2]),
        _customer(sid, "최지은", "010-9000-0004", days_ago=70, last_visit_days=68, visits=2, spend=80000,
                  points_balance=800, tags=["미방문"], consent=False, memo="문자 수신 거부 요청", interest=products[1]),
        _customer(sid, "정호석", "010-9000-0005", days_ago=30, last_visit_days=12, visits=4, spend=160000,
                  points_balance=1600, tags=["양념"], interest=products[3]),
        _customer(sid, "한수진", "010-9000-0006", days_ago=10, last_visit_days=1, visits=2, spend=63000,
                  points_balance=630, tags=["신규"], source="qr", birth_md="03-15"),
        _customer(sid, "오세훈", "010-9000-0007", days_ago=7, last_visit_days=0, visits=1, spend=45000,
                  points_balance=450, tags=["신규"], source="qr"),
        _customer(sid, "윤미래", "010-9000-0008", days_ago=320, last_visit_days=120, visits=9, spend=420000,
                  points_balance=4200, tags=["단골", "미방문"], interest=products[0]),
        _customer(sid, "강동원", "010-9000-0009", days_ago=45, last_visit_days=40, visits=3, spend=99000,
                  points_balance=990, tags=["점심"], consent=False),
        _customer(sid, "임하늘", "010-9000-0010", days_ago=3, last_visit_days=3, visits=1, spend=22000,
                  points_balance=220, tags=["신규", "양념"], source="qr"),
    ]
    # 구매 이력 몇 건
    for i, cust in enumerate(customers[:6]):
        execute("""INSERT INTO purchases (store_id, customer_id, product_id, product_name, amount, quantity,
                   points_earned, visited_at, status)
                   VALUES (?,?,?,?,?,?,?,datetime('now', ?),'completed')""",
                (sid, cust, products[i % 4], "한우", 45000, 1, 450,
                 f"-{i + 1} days"))
    # 쿠폰
    coupon_id = execute("""INSERT INTO coupons (store_id, name, description, discount_type, discount_value,
                           min_amount, valid_until, issue_limit, auto_issue, inactive_days)
                           VALUES (?,?,?,?,?,?,date('now','+60 days'),?,?,?)""",
                        (sid, "재방문 3,000원 할인", "30,000원 이상 구매 시", "amount", 3000, 30000, 100,
                         "inactive", 60))
    for cid in customers[2:6]:
        execute("""INSERT INTO coupon_issues (store_id, coupon_id, customer_id, code, expires_at)
                   VALUES (?,?,?,?,datetime('now','+60 days'))""",
                (sid, coupon_id, cid, "M" + secrets.token_hex(4).upper()))
    # 주문 2건 (접수/준비)
    for i, cust in enumerate(customers[5:7]):
        ono = f"M2612{1000 + i}"
        execute("""INSERT INTO orders (store_id, customer_id, order_no, status, payment_status, total_amount,
                   pickup_date, pickup_slot, customer_name, customer_phone, note)
                   VALUES (?,?,?,?,?,?,date('now','+1 day'),?,?,?,?)""",
                (sid, cust, ono, ["received", "accepted"][i], "unpaid", 45000 if i == 0 else 22000,
                 "11:00~12:00" if i == 0 else "17:00~18:00",
                 "한수진" if i == 0 else "오세훈", "010-9000-0006" if i == 0 else "010-9000-0007",
                 "등심 도톰하게" if i == 0 else "양념 불고기"))
        execute("""INSERT INTO order_items (order_id, store_id, product_id, product_name, unit_price, qty)
                   VALUES (last_insert_rowid(), ?, ?, ?, ?, 1)""",
                (sid, products[0], "한우 등심 1kg", 45000)) if i == 0 else execute(
                """INSERT INTO order_items (order_id, store_id, product_id, product_name, unit_price, qty)
                   VALUES ((SELECT MAX(id) FROM orders WHERE store_id=?), ?, ?, ?, ?, 1)""",
                (sid, sid, products[3], "양념 불고기 1kg", 22000))
    # 문자 발송 이력(테스트)
    execute("""INSERT INTO sms_campaigns (store_id, title, body, kind, mode, segment, status,
               recipient_count, sent_count, estimated_cost, sent_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, "12월 한우 안내", "(광고) 정담한우 정육점 12월 한우 등심 특가 안내", "promo", "phone_plan",
             "consent", "done", 6, 6, 120, store["owner_id"]))
    # AI 초안
    execute("""INSERT INTO promo_drafts (store_id, title, inputs, outputs, status, created_by)
               VALUES (?,?,?,?,?,?)""",
            (sid, "한우 등심 홍보", json.dumps({"product_name": "한우 등심 1kg", "price": 45000,
                                               "event_period": "12월 한 달", "tone": "friendly"},
                                              ensure_ascii=False),
             json.dumps({"short_sms": "정담한우 정육점 한우 등심 1kg 45,000원, 12월 한 달 준비했어요.",
                         "long_text": "정담한우 정육점에서 12월 한 달 동안 한우 등심 1kg을 45,000원에 준비했습니다.",
                         "notice": "입력한 정보만 사용했습니다."}, ensure_ascii=False),
             "approved", store["owner_id"]))
    execute("INSERT INTO ai_usage (store_id, user_id) VALUES (?,?)", (sid, store["owner_id"]))
    return len(products)


def _seed_store2(store):
    sid = store["id"]
    products = [
        _product(sid, "오이무침 500g", 5000, "아침에 무친 오이무침", 30, 0),
        _product(sid, "잡채 500g", 8000, "당면 가득 잡채", 20, 1),
        _product(sid, "김치찌개 2인분", 7000, "돼지고기 김치찌개", 15, 2),
        _product(sid, "제육볶음 500g", 9000, "매콤 제육볶음", 12, 3),
    ]
    customers = [
        _customer(sid, "김철수", "010-9000-0001", days_ago=60, last_visit_days=3, visits=8, spend=64000,
                  points_balance=640, tags=["단골", "반찬"], memo="같은 번호지만 다른 매장 고객"),
        _customer(sid, "서지안", "010-9100-0002", days_ago=120, last_visit_days=20, visits=6, spend=48000,
                  points_balance=480, tags=["단골"], interest=products[1]),
        _customer(sid, "문가영", "010-9100-0003", days_ago=40, last_visit_days=95, visits=2, spend=16000,
                  points_balance=160, tags=["미방문"]),
        _customer(sid, "배수지", "010-9100-0004", days_ago=14, last_visit_days=2, visits=2, spend=13000,
                  points_balance=130, tags=["신규"], source="qr", consent=True),
        _customer(sid, "남주혁", "010-9100-0005", days_ago=5, last_visit_days=1, visits=1, spend=9000,
                  points_balance=90, tags=["신규"], source="qr", birth_md="12-25"),
        _customer(sid, "조이", "010-9100-0006", days_ago=200, last_visit_days=70, visits=5, spend=40000,
                  points_balance=400, tags=["단골", "미방문"], consent=False),
    ]
    coupon_id = execute("""INSERT INTO coupons (store_id, name, description, discount_type, discount_value,
                           min_amount, valid_until, auto_issue)
                           VALUES (?,?,?,?,?,?,date('now','+30 days'),'signup')""",
                        (sid, "가입 감사 10% 할인", "첫 주문 10% 할인", "percent", 10, 0))
    for cid in customers[:4]:
        execute("""INSERT INTO coupon_issues (store_id, coupon_id, customer_id, code, expires_at)
                   VALUES (?,?,?,?,datetime('now','+30 days'))""",
                (sid, coupon_id, cid, "M" + secrets.token_hex(4).upper()))
    execute("""INSERT INTO orders (store_id, customer_id, order_no, status, payment_status, total_amount,
               pickup_date, pickup_slot, customer_name, customer_phone)
               VALUES (?,?,?,?,?,?,date('now'),?,?,?)""",
            (sid, customers[0], "M26129999", "done", "paid", 13000, "11:00~12:00", "김철수", "010-9000-0001"))
    return len(products)
