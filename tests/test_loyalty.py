"""포인트 만료·쿠폰 중복 사용·생일 자동 발급."""
import sqlite3
from datetime import timedelta

from conftest import one
from moaon.utils import now_kst, utc_iso


def test_expired_points_are_removed(app):
    from moaon import points
    from moaon.db import query
    store = one(app, "SELECT * FROM stores WHERE id=1")
    customer = one(app, "SELECT * FROM customers WHERE id=3")
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.execute("INSERT INTO point_lots (store_id, customer_id, earned, remaining, expires_at) "
                 "VALUES (1,?,500,500,datetime('now','-1 day'))", (customer["id"],))
    conn.execute("UPDATE customers SET point_balance = point_balance + 500 WHERE id=?", (customer["id"],))
    conn.commit()
    conn.close()
    before = one(app, "SELECT point_balance FROM customers WHERE id=3")["point_balance"]
    with app.app_context():
        expired = points.expire_due(1)
        st = query("SELECT * FROM stores WHERE id=1", one=True)
    assert expired >= 500
    assert one(app, "SELECT point_balance FROM customers WHERE id=3")["point_balance"] == before - 500
    assert one(app, "SELECT COUNT(*) AS n FROM point_transactions WHERE kind='expire'")["n"] >= 1


def test_coupon_cannot_be_used_twice(app):
    from moaon import coupons
    from moaon.db import query
    store = one(app, "SELECT * FROM stores WHERE id=1")
    customer = one(app, "SELECT * FROM customers WHERE id=2")
    with app.app_context():
        coupon = query("SELECT * FROM coupons WHERE store_id=1 LIMIT 1", one=True)
        issue_id = coupons.issue(store, coupon, customer, path="test")
        issue_row = query("SELECT * FROM coupon_issues WHERE id=?", (issue_id,), one=True)
        issue = coupons.find_issue(1, issue_row["code"])
        coupons.use(store, issue, order_id=None, amount=50000)
        used = coupons.find_issue(1, issue_row["code"])
    assert used["status"] == "used"
    with app.app_context():
        try:
            coupons.use(store, used, order_id=None, amount=50000)
            assert False, "중복 사용이 허용됨"
        except coupons.CouponError:
            pass


def test_birthday_coupon_auto_issued(app):
    from moaon import coupons
    from moaon.db import query
    store = one(app, "SELECT * FROM stores WHERE id=1")
    today_md = now_kst().strftime("%m-%d")
    conn = sqlite3.connect(app.config["DATABASE"])
    customer_id = conn.execute(
        "INSERT INTO customers (store_id,name,phone,birth_md) VALUES (1,'생일고객','01070007777',?)",
        (today_md,)).lastrowid
    coupon_id = conn.execute(
        """INSERT INTO coupons (store_id,name,discount_type,discount_value,auto_issue,is_active)
           VALUES (1,'생일 쿠폰','amount',5000,'birthday',1)""").lastrowid
    conn.commit()
    conn.close()
    customer = one(app, "SELECT * FROM customers WHERE id=?", (customer_id,))
    with app.app_context():
        created = coupons.auto_issue_due(store, customer)
    assert created
    issue = one(app, "SELECT * FROM coupon_issues WHERE coupon_id=? AND customer_id=?",
                (coupon_id, customer_id))
    assert issue["status"] == "issued"
