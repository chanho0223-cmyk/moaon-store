"""고객 등록·수정·수신동의·포인트·구매·가져오기."""
import io

from conftest import all_rows, csrf, login, one


def test_create_customer_and_duplicate(app, client):
    login(client)
    token = csrf(client, "/app/customers/new")
    response = client.post("/app/customers/new", data={
        "_csrf": token, "name": "새고객", "phone": "010-7000-1000",
        "memo": "메모", "tags": "단골, 테스트", "consent": "1",
        "interest_product_id": "1", "first_visit_at": "2026-12-01"}, follow_redirects=True)
    assert response.status_code == 200
    row = one(app, "SELECT * FROM customers WHERE phone='01070001000'")
    assert row["name"] == "새고객"
    assert row["marketing_consent"] == 1
    assert row["consent_path"] == "매장 직접등록"
    assert row["visit_count"] == 1
    consent = one(app, "SELECT * FROM customer_consents WHERE customer_id=?", (row["id"],))
    assert consent["agreed"] == 1

    token = csrf(client, "/app/customers/new")
    response = client.post("/app/customers/new", data={
        "_csrf": token, "name": "중복", "phone": "010-7000-1000"}, follow_redirects=True)
    assert "이미 등록된 번호" in response.get_data(as_text=True)


def test_update_and_consent_history(app, client):
    login(client)
    customer = one(app, "SELECT * FROM customers WHERE phone='01090000002'")
    token = csrf(client, f"/app/customers/{customer['id']}")
    client.post(f"/app/customers/{customer['id']}/consent",
                data={"_csrf": token, "agreed": "0"}, follow_redirects=True)
    updated = one(app, "SELECT marketing_consent FROM customers WHERE id=?", (customer["id"],))
    assert updated["marketing_consent"] == 0
    history = all_rows(app, "SELECT agreed, path FROM customer_consents WHERE customer_id=? ORDER BY id",
                       (customer["id"],))
    assert history[-1]["agreed"] == 0
    assert history[-1]["path"] == "매장 앱"

    token = csrf(client, f"/app/customers/{customer['id']}/edit")
    response = client.post(f"/app/customers/{customer['id']}/edit", data={
        "_csrf": token, "name": "이영희수정", "phone": "010-9000-0002",
        "memo": "수정 메모", "tags": "단골,수정", "interest_product_id": "2"}, follow_redirects=True)
    assert response.status_code == 200
    updated = one(app, "SELECT name, memo FROM customers WHERE id=?", (customer["id"],))
    assert updated["name"] == "이영희수정"
    assert "수정" in updated["memo"]


def test_points_adjust_and_negative_guard(app, client):
    login(client)
    customer = one(app, "SELECT * FROM customers WHERE phone='01090000009'")
    token = csrf(client, f"/app/customers/{customer['id']}")
    client.post(f"/app/customers/{customer['id']}/points",
                data={"_csrf": token, "delta": "500", "reason": "지급"}, follow_redirects=True)
    assert one(app, "SELECT point_balance FROM customers WHERE id=?", (customer["id"],))["point_balance"] == 1490
    token = csrf(client, f"/app/customers/{customer['id']}")
    response = client.post(f"/app/customers/{customer['id']}/points",
                           data={"_csrf": token, "delta": "-99999", "reason": "과차감"}, follow_redirects=True)
    assert "보유 포인트" in response.get_data(as_text=True) or "많이" in response.get_data(as_text=True)
    assert one(app, "SELECT point_balance FROM customers WHERE id=?", (customer["id"],))["point_balance"] == 1490


def test_purchase_then_refund_restores_points_and_visits(app, client):
    login(client)
    customer = one(app, "SELECT * FROM customers WHERE phone='01090000003'")
    before = dict(customer)
    token = csrf(client, f"/app/customers/{customer['id']}")
    client.post(f"/app/customers/{customer['id']}/purchases", data={
        "_csrf": token, "product_id": "1", "amount": "45000", "quantity": "1",
        "visited_on": "2026-12-03"}, follow_redirects=True)
    after = one(app, "SELECT * FROM customers WHERE id=?", (customer["id"],))
    assert after["point_balance"] == before["point_balance"] + 450
    assert after["visit_count"] == before["visit_count"] + 1
    purchase = one(app, "SELECT * FROM purchases WHERE customer_id=? ORDER BY id DESC", (customer["id"],))
    assert purchase["points_earned"] == 450

    token = csrf(client, f"/app/customers/{customer['id']}")
    client.post(f"/app/purchases/{purchase['id']}/refund",
                data={"_csrf": token, "reason": "환불"}, follow_redirects=True)
    refunded = one(app, "SELECT * FROM customers WHERE id=?", (customer["id"],))
    assert refunded["point_balance"] == before["point_balance"]
    assert refunded["visit_count"] == before["visit_count"]
    assert refunded["total_spend"] == before["total_spend"]
    assert one(app, "SELECT status FROM purchases WHERE id=?", (purchase["id"],))["status"] == "refunded"


def test_csv_import_skips_duplicates(app, client):
    login(client)
    token = csrf(client, "/app/import")
    content = ("이름,전화번호,메모,태그,수신동의\n"
               "가져온고객,010-8888-1111,메모,가져옴,Y\n"
               "중복번호,010-9000-0001,이미있음,,\n"
               "잘못된번호,1234,,,\n").encode("utf-8-sig")
    response = client.post("/app/import", data={
        "_csrf": token, "file": (io.BytesIO(content), "customers.csv")},
        content_type="multipart/form-data", follow_redirects=False)
    assert response.status_code == 302
    job_id = int(response.headers["Location"].rstrip("/").split("/")[-1])
    job = one(app, "SELECT * FROM import_jobs WHERE id=?", (job_id,))
    assert job["created"] == 1
    assert job["skipped"] == 1
    assert job["failed"] == 1
    imported = one(app, "SELECT * FROM customers WHERE phone='01088881111'")
    assert imported["marketing_consent"] == 1
    assert imported["source"] == "csv"


def test_contact_import_only_selected(app, client):
    login(client)
    token = csrf(client, "/app/import")
    response = client.post("/app/import", data={
        "_csrf": token,
        "contacts_json": '[{"name":"연락처고객","phone":"010-6666-7777"}]'}, follow_redirects=False)
    assert response.status_code == 302
    row = one(app, "SELECT * FROM customers WHERE phone='01066667777'")
    assert row["source"] == "contact"
    assert row["marketing_consent"] == 0
    # 연락처로 가져온 고객은 마케팅 문자 대상에서 빠진다
    from moaon import comms
    store = one(app, "SELECT * FROM stores WHERE id=1")
    with app.app_context():
        pv = comms.preview(store, body="안내", kind="promo", segment="consent")
    phones = [c["phone"] for c in pv["eligible"]]
    assert "01066667777" not in phones


def test_customer_delete_is_soft_and_audited(app, client):
    login(client)
    customer = one(app, "SELECT * FROM customers WHERE phone='01090000010'")
    token = csrf(client, f"/app/customers/{customer['id']}")
    response = client.post(f"/app/customers/{customer['id']}/delete", data={"_csrf": token}, follow_redirects=True)
    assert response.status_code == 200
    assert one(app, "SELECT deleted_at FROM customers WHERE id=?", (customer["id"],))["deleted_at"]
    assert one(app, "SELECT COUNT(*) AS n FROM audit_logs WHERE action='customer.delete'")["n"] >= 1
