"""주문·쿠폰·재고·포인트 복원, 예약."""
import pytest

from conftest import all_rows, csrf, login, one, request_customer_otp


def _issue_coupon(app, customer_id=1):
    from moaon import coupons
    from moaon.db import query
    with app.app_context():
        store = query("SELECT * FROM stores WHERE id=1", one=True)
        coupon = query("SELECT * FROM coupons WHERE store_id=1 LIMIT 1", one=True)
        customer = query("SELECT * FROM customers WHERE id=?", (customer_id,), one=True)
        if not coupon:
            coupon_id = coupons.create_coupon(store, name="테스트 3천원", discount_value=3000,
                                              min_amount=30000, valid_until="2026-12-31")
            coupon = query("SELECT * FROM coupons WHERE id=?", (coupon_id,), one=True)
        try:
            coupons.issue(store, coupon, customer, path="test")
        except coupons.CouponError:
            pass
        issue = query("""SELECT * FROM coupon_issues WHERE customer_id=? AND coupon_id=?
                         AND status='issued' ORDER BY id DESC""", (customer_id, coupon["id"]), one=True)
        return dict(issue) if issue else None


def _place_order(client, **overrides):
    data = {"_csrf": csrf(client, "/s/jeongdam-hanwoo/order"),
            "product_id": "1", "qty": "2", "pickup_date": "2026-12-05", "pickup_slot": "11:00~12:00",
            "points_used": "0", "name": "김철수", "phone": "010-9000-0001", "note": ""}
    data.update(overrides)
    return client.post("/s/jeongdam-hanwoo/order", data=data, follow_redirects=False)


def test_order_creates_and_cancel_restores_everything(app, client):
    login(client)
    issue = _issue_coupon(app)
    customer = one(app, "SELECT * FROM customers WHERE id=1")
    stock_before = one(app, "SELECT stock FROM products WHERE id=1")["stock"]
    web = app.test_client()
    request_customer_otp(web, app, "010-9000-0001")
    response = _place_order(web, qty="2", points_used="1000", coupon_code=issue["code"])
    assert response.status_code == 302
    order = one(app, "SELECT * FROM orders ORDER BY id DESC")
    assert order["total_amount"] == 45000 * 2 - 3000 - 1000
    assert order["coupon_discount"] == 3000
    assert one(app, "SELECT stock FROM products WHERE id=1")["stock"] == stock_before - 2
    assert one(app, "SELECT point_balance FROM customers WHERE id=1")["point_balance"] == customer["point_balance"] - 1000
    assert one(app, "SELECT status FROM coupon_issues WHERE id=?", (issue["id"],))["status"] == "used"

    token = csrf(client, f"/app/orders/{order['id']}")
    client.post(f"/app/orders/{order['id']}/cancel", data={"_csrf": token, "reason": "고객 취소"},
                follow_redirects=True)
    assert one(app, "SELECT stock FROM products WHERE id=1")["stock"] == stock_before
    assert one(app, "SELECT point_balance FROM customers WHERE id=1")["point_balance"] == customer["point_balance"]
    assert one(app, "SELECT status FROM coupon_issues WHERE id=?", (issue["id"],))["status"] == "issued"
    assert one(app, "SELECT status FROM orders WHERE id=?", (order["id"],))["status"] == "canceled"


def test_double_cancel_and_stock_guard(app, client):
    login(client)
    stock = one(app, "SELECT stock FROM products WHERE id=1")["stock"]
    web = app.test_client()
    request_customer_otp(web, app, "010-9000-0002")
    # 재고보다 많이 주문
    response = _place_order(web, qty=str(stock + 1))
    assert response.status_code == 302
    assert one(app, "SELECT COUNT(*) AS n FROM orders")["n"] >= 2  # 시드 주문만
    assert one(app, "SELECT stock FROM products WHERE id=1")["stock"] == stock
    # 정상 주문 후 두 번 취소
    response = _place_order(web, qty="1", points_used="0", coupon_code="")
    order = one(app, "SELECT * FROM orders ORDER BY id DESC")
    token = csrf(client, f"/app/orders/{order['id']}")
    client.post(f"/app/orders/{order['id']}/cancel", data={"_csrf": token, "reason": "취소1"}, follow_redirects=True)
    before = one(app, "SELECT stock FROM products WHERE id=1")["stock"]
    response = client.post(f"/app/orders/{order['id']}/cancel", data={"_csrf": token, "reason": "취소2"},
                           follow_redirects=True)
    assert "이미 취소" in response.get_data(as_text=True)
    assert one(app, "SELECT stock FROM products WHERE id=1")["stock"] == before


def test_complete_then_refund_restores_stock_and_points(app, client):
    login(client)
    customer = one(app, "SELECT * FROM customers WHERE id=2")
    stock = one(app, "SELECT stock FROM products WHERE id=2")["stock"]
    web = app.test_client()
    request_customer_otp(web, app, "010-9000-0002")
    response = _place_order(web, product_id="2", qty="1", points_used="0", coupon_code="")
    order = one(app, "SELECT * FROM orders ORDER BY id DESC")
    token = csrf(client, f"/app/orders/{order['id']}")
    for status in ("accepted", "ready", "done"):
        client.post(f"/app/orders/{order['id']}/status", data={"_csrf": token, "status": status},
                    follow_redirects=True)
    done = one(app, "SELECT * FROM orders WHERE id=?", (order["id"],))
    assert done["status"] == "done"
    assert done["points_earned"] > 0
    assert one(app, "SELECT point_balance FROM customers WHERE id=2")["point_balance"] > customer["point_balance"]
    # 결제 완료로 표시 후 환불
    token = csrf(client, f"/app/orders/{order['id']}")
    client.post(f"/app/orders/{order['id']}/payment", data={"_csrf": token, "payment_status": "paid"},
                follow_redirects=True)
    token = csrf(client, f"/app/orders/{order['id']}")
    client.post(f"/app/orders/{order['id']}/refund", data={"_csrf": token, "reason": "환불"},
                follow_redirects=True)
    refunded = one(app, "SELECT * FROM orders WHERE id=?", (order["id"],))
    assert refunded["status"] == "canceled"
    assert refunded["payment_status"] == "refunded"
    assert one(app, "SELECT stock FROM products WHERE id=2")["stock"] >= stock  # 환불 시 재고 복원
    assert one(app, "SELECT point_balance FROM customers WHERE id=2")["point_balance"] == customer["point_balance"]


def test_payment_double_processing_blocked(app, client):
    login(client)
    order = one(app, "SELECT * FROM orders WHERE store_id=1 AND status='received' LIMIT 1")
    token = csrf(client, f"/app/orders/{order['id']}")
    client.post(f"/app/orders/{order['id']}/payment", data={"_csrf": token, "payment_status": "paid"},
                follow_redirects=True)
    token = csrf(client, f"/app/orders/{order['id']}")
    response = client.post(f"/app/orders/{order['id']}/payment", data={"_csrf": token, "payment_status": "paid"},
                           follow_redirects=True)
    assert "이미 처리된 결제" in response.get_data(as_text=True)


def test_reservation_flow(app, client):
    login(client)
    web = app.test_client()
    request_customer_otp(web, app, "010-9000-0001")
    token = csrf(web, "/s/jeongdam-hanwoo/reserve")
    response = web.post("/s/jeongdam-hanwoo/reserve", data={
        "_csrf": token, "reserved_date": "2026-12-10", "reserved_time": "18:00", "party_size": "3",
        "name": "김철수", "phone": "010-9000-0001", "note": "창가"}, follow_redirects=False)
    assert response.status_code == 302
    row = one(app, "SELECT * FROM reservations ORDER BY id DESC")
    assert row["party_size"] == 3 and row["status"] == "requested"
    token = csrf(client, "/app/reservations")
    client.post(f"/app/reservations/{row['id']}/status", data={"_csrf": token, "status": "confirmed"},
                follow_redirects=True)
    assert one(app, "SELECT status FROM reservations WHERE id=?", (row["id"],))["status"] == "confirmed"
