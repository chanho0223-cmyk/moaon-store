"""역할·권한(RBAC)과 화면 통합."""
from conftest import csrf, login, one


def test_owner_pages_load(app):
    client = app.test_client()
    login(client, "010-1111-2222")
    paths = ["/app", "/app/more", "/app/customers", "/app/customers/1", "/app/customers/new",
             "/app/customers/1/edit", "/app/import", "/app/qr", "/app/sms", "/app/sms/history",
             "/app/promo", "/app/promo/1", "/app/coupons", "/app/coupons/1", "/app/orders",
             "/app/orders/1", "/app/reservations", "/app/analytics", "/app/calls",
             "/app/settings", "/app/products", "/app/staff", "/app/staff/new", "/app/devices",
             "/app/audit", "/app/account"]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, (path, response.status_code)


def test_staff_can_view_customers_but_not_settings_or_points(app):
    staff = app.test_client()
    login(staff, "010-5555-6666")
    assert staff.get("/app/customers").status_code == 200
    assert staff.get("/app/settings").status_code == 403
    assert staff.get("/app/staff").status_code == 403
    customer = one(app, "SELECT * FROM customers WHERE store_id=1 LIMIT 1")
    token = csrf(staff, "/app/account")
    response = staff.post(f"/app/customers/{customer['id']}/points",
                          data={"_csrf": token, "delta": "100", "reason": "권한없음"})
    assert response.status_code == 403
    assert one(app, "SELECT point_balance FROM customers WHERE id=?", (customer["id"],))["point_balance"] == customer["point_balance"]


def test_manager_can_adjust_points_and_see_settings(app):
    manager = app.test_client()
    login(manager, "010-3333-4444")
    assert manager.get("/app/settings").status_code == 200
    customer = one(app, "SELECT * FROM customers WHERE store_id=1 LIMIT 1")
    token = csrf(manager, f"/app/customers/{customer['id']}")
    manager.post(f"/app/customers/{customer['id']}/points",
                 data={"_csrf": token, "delta": "100", "reason": "매니저 지급"}, follow_redirects=True)
    assert one(app, "SELECT point_balance FROM customers WHERE id=?", (customer["id"],))["point_balance"] == customer["point_balance"] + 100


def test_public_store_pages_load(app):
    client = app.test_client()
    for path in ("/", "/s/jeongdam-hanwoo", "/s/sodam-banchan", "/s/jeongdam-hanwoo/points",
                 "/s/jeongdam-hanwoo/join", "/s/jeongdam-hanwoo/manifest.webmanifest",
                 "/s/jeongdam-hanwoo/icon-192.png", "/s/jeongdam-hanwoo/qr.png"):
        response = client.get(path)
        assert response.status_code in (200, 302), path


def test_qr_join_creates_customer_with_consent_path(app):
    store = one(app, "SELECT * FROM stores WHERE id=1")
    client = app.test_client()
    response = client.get(f"/s/jeongdam-hanwoo/join?t={store['qr_token']}")
    assert response.status_code == 200
    token = csrf(client, f"/s/jeongdam-hanwoo/join?t={store['qr_token']}")
    response = client.post("/s/jeongdam-hanwoo/join", data={
        "_csrf": token, "t": store["qr_token"], "name": "QR고객", "phone": "010-6111-2222",
        "privacy": "1", "consent": "1", "birth_md": "05-05"}, follow_redirects=True)
    assert response.status_code == 200
    row = one(app, "SELECT * FROM customers WHERE phone='01061112222'")
    assert row["source"] == "qr"
    assert row["consent_path"] == "QR 가입"
    assert row["marketing_consent"] == 1
    assert row["birth_md"] == "05-05"
    assert one(app, "SELECT * FROM customer_consents WHERE customer_id=? AND kind='privacy'", (row["id"],))


def test_qr_join_requires_valid_token(app):
    client = app.test_client()
    response = client.get("/s/jeongdam-hanwoo/join?t=wrong", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/s/jeongdam-hanwoo")
