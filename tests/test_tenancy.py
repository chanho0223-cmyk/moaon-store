"""매장 간 데이터 완전 분리(테넌트 격리)."""
from conftest import all_rows, csrf, login, one


def test_same_phone_is_two_different_customers(app):
    rows = all_rows(app, "SELECT store_id, name, phone FROM customers WHERE phone='01090000001' ORDER BY store_id")
    assert len(rows) == 2
    assert rows[0]["name"] == "김철수"
    assert rows[1]["name"] == "김철수"
    assert rows[0]["store_id"] != rows[1]["store_id"]


def test_cross_store_customer_read_is_404(app, client):
    login(client, "010-1111-2222")
    customer = one(app, "SELECT id FROM customers WHERE store_id=1 ORDER BY id LIMIT 1")
    other = app.test_client()
    login(other, "010-7777-8888")
    response = other.get(f"/app/customers/{customer['id']}")
    assert response.status_code == 404


def test_cross_store_write_is_blocked(app, client):
    login(client, "010-1111-2222")
    customer = one(app, "SELECT * FROM customers WHERE store_id=1 ORDER BY id LIMIT 1")
    other = app.test_client()
    login(other, "010-7777-8888")
    token = csrf(other, "/app/account")
    response = other.post(f"/app/customers/{customer['id']}/points",
                          data={"_csrf": token, "delta": "9999", "reason": "침범"})
    assert response.status_code == 404
    assert one(app, "SELECT point_balance FROM customers WHERE id=?", (customer["id"],))["point_balance"] == customer["point_balance"]


def test_cross_store_order_is_404(app):
    order = one(app, "SELECT id FROM orders WHERE store_id=1 ORDER BY id LIMIT 1")
    other = app.test_client()
    login(other, "010-7777-8888")
    assert other.get(f"/app/orders/{order['id']}").status_code == 404
    token = csrf(other, "/app/account")
    assert other.post(f"/app/orders/{order['id']}/cancel", data={"_csrf": token}).status_code == 404


def test_customer_list_only_own_store(app):
    client = app.test_client()
    login(client, "010-7777-8888")
    html = client.get("/app/customers").get_data(as_text=True)
    assert "박민수" not in html   # 1번 매장 고객
    assert "서지안" in html       # 2번 매장 고객
    assert "김철수" in html       # 두 매장 모두 있지만 2번 매장 데이터만


def test_api_device_token_is_store_scoped(app):
    from moaon.routes import api as api_module
    conn = __import__("sqlite3").connect(app.config["DATABASE"])
    conn.execute("""INSERT INTO devices (store_id, name, token_hash) VALUES (1,'테스트기기',?)""",
                 (__import__("hashlib").sha256(b"token-one").hexdigest(),))
    conn.commit()
    conn.close()
    client = app.test_client()
    response = client.post("/api/v1/call-events", json={"phone": "010-9000-0001", "direction": "outgoing", "duration": 30},
                           headers={"Authorization": "Bearer token-two"})
    assert response.status_code == 401
    response = client.post("/api/v1/call-events", json={"phone": "010-9000-0001", "direction": "outgoing", "duration": 30},
                           headers={"Authorization": "Bearer token-one"})
    assert response.status_code == 200
    assert response.get_json()["store"] == "정담한우 정육점"
